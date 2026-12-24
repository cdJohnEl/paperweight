"""Run one whole round on a local Bittensor chain: subnet, two miners, one validator, weights.

    docker run -d -p 9944:9944 ghcr.io/raofoundation/subtensor-localnet:testnet
    python tools/try_local_chain.py

It pays with the local chain's public development account, so no real wallet is involved.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import bittensor as bt
from bittensor.sp_core import Keypair

ROOT = Path(__file__).parent.parent
ENDPOINT = "ws://127.0.0.1:9944"
PAGE = "second-shelf"
ANSWERS = {"reference": 8091, "by-hand": 8092}


def wallet(home: str, hotkey: str) -> bt.Wallet:
    w = bt.Wallet(name="local", hotkey=hotkey, path=home)
    alice = Keypair.create_from_uri("//Alice")
    w._set_coldkey(alice, encrypt=False, overwrite=True, save_coldkey_to_env=False, coldkey_password=None)
    w._set_coldkeypub(alice, overwrite=True)
    w.create_new_hotkey(use_password=False, overwrite=True, suppress=True)
    return w


def send(sub: bt.Subtensor, intent, w: bt.Wallet, tries: int = 1) -> None:
    for _ in range(tries):
        result = sub.execute(intent, w)
        if result.success:
            print(f"ok   {intent.op}", flush=True)
            return
        time.sleep(1)
    raise SystemExit(f"{intent.op} failed: {result.message}")


def main() -> None:
    sub = bt.Subtensor(ENDPOINT)
    home = tempfile.mkdtemp(prefix="paperweight-")
    print("wallets and files in", home)
    owner = wallet(home, "owner")
    before = {n.netuid for n in sub.subnets.subnets()}
    send(sub, bt.RegisterSubnet(hotkey_ss58=owner.hotkey.ss58_address), owner)
    netuid = ({n.netuid for n in sub.subnets.subnets()} - before).pop()
    print("netuid", netuid, flush=True)

    validator, miners = wallet(home, "validator"), {name: wallet(home, name) for name in ANSWERS}
    for w in (validator, *miners.values()):
        send(sub, bt.BurnedRegister(netuid=netuid, hotkey_ss58=w.hotkey.ss58_address), w)
    send(sub, bt.StartCall(netuid=netuid), owner)
    send(sub, bt.AddStake(validator.hotkey.ss58_address, netuid, 1000, slippage_protection=False), validator)
    # Hidden weights need the drand beacon, which a local chain without internet cannot reach.
    # The chain refuses owner settings for a few blocks around each epoch, hence the retries.
    send(sub, bt.SetHyperparameter(netuid, "commit_reveal_weights_enabled", False), owner, tries=30)

    pages, answers = Path(home) / "pages", ROOT / "site" / "round" / PAGE
    pages.mkdir()
    (pages / PAGE).symlink_to(ROOT / "pages" / PAGE)
    common = [sys.executable, "-m", "paperweight.cli"]
    flags = ["--netuid", str(netuid), "--network", ENDPOINT, "--wallet", "local"]
    flags += ["--wallet-path", home, "--pages", str(pages)]
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    running = []
    try:
        for name, port in ANSWERS.items():
            folder = Path(home) / "answers" / name
            folder.mkdir(parents=True)
            (folder / PAGE).symlink_to(answers / name)
            cmd = [*common, "miner", *flags, "--hotkey", name, "--port", str(port), "--once"]
            cmd += ["--url", f"http://127.0.0.1:{port}", "--answers", str(folder), "--public", f"{home}/public-{name}"]
            running.append(subprocess.Popen(cmd, env=env))
        cmd = [*common, "validator", *flags, "--hotkey", "validator", "--once", "--allow-private"]
        subprocess.run([*cmd, "--state", f"{home}/state"], env=env, check=True)
    finally:
        for p in running:
            p.terminate()

    names = {w.hotkey.ss58_address: n for n, w in {"owner (burn)": owner, "validator": validator, **miners}.items()}
    uids = {n.uid: names[n.hotkey] for n in sub.subnets.metagraph(netuid=netuid, commitments=False).neurons}
    print("uids", uids)
    print("weights on chain", sub.weights.weights(netuid))


if __name__ == "__main__":
    main()
