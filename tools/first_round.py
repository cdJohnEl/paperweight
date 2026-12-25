"""Create a subnet and run one whole round on it: two miners, one validator, weights.

On a local chain, paid for by its public development account:

    docker run -d -p 9944:9944 ghcr.io/raofoundation/subtensor-localnet:testnet
    python tools/first_round.py --network local

On the public test network, with your own wallet. It shows the cost and asks before spending:

    python tools/first_round.py --network test --wallet paperweight --hotkey owner

The miners and the validator all run in this one process, on this one machine.
"""

from __future__ import annotations

import argparse
import getpass
import os
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import bittensor as bt
from bittensor.sp_core import Keypair

from paperweight import cli
from paperweight.chain import Chain
from paperweight.protocol import ROUND, Clock

ROOT = Path(__file__).parent.parent
MINERS = {"reference": 8091, "by-hand": 8092}
ROOM = 60  # blocks needed before the lock closes
SPARE = 0.15  # TAO kept for the stake and fees


def send(sub: bt.Subtensor, intent, w: bt.Wallet, tries: int = 1) -> None:
    for attempt in range(tries):
        result = sub.execute(intent, w)
        if result.success:
            print(f"ok   {intent.op}", flush=True)
            return
        if attempt < tries - 1:
            print(f"     {intent.op}: {result.message} Trying again.", flush=True)
            time.sleep(sub.block_time())
    raise SystemExit(f"{intent.op} failed: {result.message}")


def open_wallets(args) -> tuple[bt.Wallet, dict[str, bt.Wallet]]:
    """The owner's wallet, plus one hotkey per miner under the same coldkey."""
    if args.network == "local":
        path, alice = tempfile.mkdtemp(prefix="paperweight-"), Keypair.create_from_uri("//Alice")
        owner = bt.Wallet("local", "owner", path)
        owner._set_coldkey(alice, encrypt=False, overwrite=True, save_coldkey_to_env=False, coldkey_password=None)
        owner._set_coldkeypub(alice, overwrite=True)
        owner.create_new_hotkey(suppress=True)
        password = None
    else:
        path = args.wallet_path
        owner = bt.Wallet(args.wallet, args.hotkey, path)
        password = getpass.getpass(f"Password for wallet '{args.wallet}': ")
        owner.coldkey_file.save_password_to_env(password)  # this process only, so the SDK asks once
    miners = {name: bt.Wallet(owner.name, f"miner-{name}", path) for name in MINERS}
    for w in (owner, *miners.values()):
        w.get_coldkey(password)
        if not Path(w.hotkey_file.path).exists():
            w.create_new_hotkey(suppress=True)
    return owner, miners


def create_subnet(sub: bt.Subtensor, owner: bt.Wallet, ask: bool) -> int:
    price, funds = sub.subnets.subnet_registration_cost(), sub.balances.get(owner.coldkeypub.ss58_address)
    print(f"A new subnet costs {price}. This wallet holds {funds}.")
    if ask and input("Create it? Type yes: ").strip().lower() != "yes":
        raise SystemExit("Nothing was spent.")
    send(sub, bt.RegisterSubnet(hotkey_ss58=owner.hotkey.ss58_address), owner)
    netuid = max(sub.neurons.netuids_for_hotkey(owner.hotkey.ss58_address))
    print(f"\n    NetUID {netuid}\n", flush=True)
    return netuid


def wait_for_price(sub: bt.Subtensor, netuid: int, owner: bt.Wallet) -> None:
    """A new subnet starts with a high miner price, which halves about every 360 blocks."""
    told = False
    while True:
        price, funds = sub.subnets.burn(netuid), sub.balances.get(owner.coldkeypub.ss58_address)
        if price.tao * 1.05 + SPARE <= funds.tao:
            return
        if not told:
            print(
                f"A miner's place costs {price} and the wallet holds {funds}. Waiting for the price to fall.",
                flush=True,
            )
            told = True
        time.sleep(sub.block_time())


def registered(sub: bt.Subtensor, netuid: int) -> dict[str, object]:
    """Everyone on the subnet, by hotkey."""
    return {n.hotkey: n for n in sub.subnets.metagraph(netuid=netuid, commitments=False).neurons}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--network", choices=["local", "test"], required=True)
    parser.add_argument("--wallet", default="paperweight")
    parser.add_argument("--hotkey", default="owner")
    parser.add_argument("--wallet-path", default=str(Path.home() / ".bittensor" / "wallets"))
    parser.add_argument("--netuid", type=int, help="use a subnet this wallet already owns")
    parser.add_argument("--stake", type=float, default=0.1, help="TAO to stake on the validator")
    args = parser.parse_args()

    sub, (owner, miners) = bt.Subtensor(os.environ.get("PAPERWEIGHT_ENDPOINT", args.network)), open_wallets(args)
    netuid = args.netuid or create_subnet(sub, owner, ask=args.network == "test")

    here = registered(sub, netuid)
    for w in miners.values():
        if w.hotkey.ss58_address not in here:
            wait_for_price(sub, netuid, owner)
            send(sub, bt.BurnedRegister(netuid=netuid, hotkey_ss58=w.hotkey.ss58_address), w, tries=30)
    if not sub.subnets.subnet_hyperparameters(netuid)["subnet_is_active"]:
        send(sub, bt.StartCall(netuid=netuid), owner, tries=30)
    if not here.get(owner.hotkey.ss58_address):
        raise SystemExit("This wallet's hotkey is not on that subnet.")
    if not here[owner.hotkey.ss58_address].total_stake.rao:
        # The owner's hotkey validates: the chain does not hold it to the minimum stake for setting weights.
        send(sub, bt.AddStake(owner.hotkey.ss58_address, netuid, args.stake, slippage_protection=False), owner)
    if args.network == "local":
        # Hidden weights need an outside randomness service that a local chain may not reach.
        # Owner settings are refused for a few blocks around each epoch, hence the retries.
        send(sub, bt.SetHyperparameter(netuid, "commit_reveal_weights_enabled", False), owner, tries=30)

    block = sub.finalized_block
    if block > Clock.at(block).lock_block - ROOM:
        start = Clock.at(block).start + ROUND
        print(f"Waiting for the next round, at block {start}. It is block {block} now.", flush=True)
        while sub.finalized_block < start:
            time.sleep(sub.block_time())
    minutes = (ROUND * sub.block_time()) / 60
    print(f"A round is {ROUND} blocks, about {minutes:.0f} minutes. Leave this window open.", flush=True)

    work = Path(tempfile.mkdtemp(prefix="paperweight-round-"))
    common = {"pages": str(ROOT / "pages"), "once": True}
    for name, port in MINERS.items():
        answers = work / name
        answers.mkdir()
        for page in sorted((ROOT / "pages").iterdir()):
            (answers / page.name).symlink_to(ROOT / "site" / "round" / page.name / name)
        options = SimpleNamespace(**common, port=port, url=f"http://127.0.0.1:{port}", answers=str(answers))
        options.public = str(work / f"public-{name}")
        chain = Chain(netuid, args.network, miners[name])
        threading.Thread(target=cli.run_miner, args=(options, chain), daemon=True).start()

    options = SimpleNamespace(**common, state=str(work / "state"), burn_uid=0, grace=10, allow_private=True)
    cli.run_validator(options, Chain(netuid, args.network, owner))

    names = {w.hotkey.ss58_address: n for n, w in {"owner, burned": owner, **miners}.items()}
    uids = {n.uid: names.get(hotkey, "someone else") for hotkey, n in registered(sub, netuid).items()}
    print("\nNetUID", netuid)
    shown = sub.weights.weights(netuid)
    if not shown:
        print("The weights are hidden for now. The chain reveals them after the next epoch.")
    for weights in shown.values():
        for uid, share in weights.items():
            print(f"  {share:6.1%}  UID {uid}, {uids.get(uid, 'gone')}")


if __name__ == "__main__":
    main()
