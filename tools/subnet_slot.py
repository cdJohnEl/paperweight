"""Create a subnet at the moment the chain allows one.

A chain accepts one new subnet per `NetworkRateLimit` blocks, from anyone. On the public test network that
is one slot about every 2.4 hours, and it is usually taken within a block or two. So this waits for the
opening, sends right at it, and waits for the next one if somebody else got there first.

It cannot pay twice. It looks for a subnet this wallet already owns before every slot, every copy it sends
for a slot carries the same account nonce, so the chain can accept only one, and those copies expire long
before the next slot opens.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta

import bittensor as bt

STORE = bt.storage.SubtensorModule
EARLY = 3  # blocks before the opening to get the transaction ready
LIFE = 32  # blocks a sent transaction stays valid
PAUSE = 0.15  # seconds between copies while the slot is still shut


def owned(sub: bt.Subtensor, owner: bt.Wallet, block: int | None = None) -> int | None:
    """The newest subnet that belongs to this wallet and hotkey."""
    mine = [
        n
        for n in sub.neurons.netuids_for_hotkey(owner.hotkey.ss58_address, block=block)
        if sub.query(STORE.SubnetOwner, [n], block=block) == owner.coldkeypub.ss58_address
    ]
    return max(mine, default=None)


def queued(sub: bt.Subtensor, owner: bt.Wallet, block: int | None = None) -> bool:
    """Paid for, but waiting for the chain to clear an old subnet out of the way."""
    return owner.coldkeypub.ss58_address in str(sub.query(STORE.NetworkRegistrationQueue, block=block))


def nonce(sub: bt.Subtensor, owner: bt.Wallet, block: int | None = None) -> int:
    return sub.query(bt.storage.System.Account, [owner.coldkeypub.ss58_address], block=block)["nonce"]


def last_registration(sub: bt.Subtensor, block: int | None = None) -> int:
    return sub.query(STORE.LastRateLimitedBlock, ["NetworkLastRegistered"], block=block) or 0


def opening(sub: bt.Subtensor) -> int:
    """The first block that can hold a new subnet."""
    last = last_registration(sub)
    return last + sub.query(STORE.NetworkRateLimit) if last else 0


def send_at_opening(sub: bt.Subtensor, owner: bt.Wallet, opens: int, used: int) -> str | None:
    """Send copies until the node takes one. Returns what the node said if it never did."""
    call = bt.calls.SubtensorModule.register_network(hotkey=owner.hotkey.ss58_address)
    ready = sub.prepare_call(call, address=owner.coldkeypub.ss58_address, nonce=used, period=LIFE)
    said, head, seen = None, sub.block, 0.0
    while head < opens + 2:
        # A node ignores a transaction it has already refused, so each copy needs a signature of its own.
        try:
            result = sub.submit_signature(
                ready, owner.coldkey.sign(ready.payload), wait_for_inclusion=False, wait_for_finalization=False
            )
            if result.success:
                return None
            said = result.message
        except bt.BittensorError as error:
            said = str(error)
        time.sleep(PAUSE)
        if time.monotonic() - seen > 2:
            head, seen = sub.block, time.monotonic()
    return said


def outcome(sub: bt.Subtensor, owner: bt.Wallet, used: int, until: int) -> int | None:
    """The NetUID if this wallet got the slot, or None once it is final that it did not."""
    told = False
    while True:
        block = sub.finalized_block
        netuid = owned(sub, owner, block)
        if netuid is not None:
            return netuid
        if queued(sub, owner, block):
            if not told:
                print("Paid. The chain is clearing room for the subnet. Leave this running.", flush=True)
                told = True
        elif nonce(sub, owner, block) > used or block > until:
            # Read again: the subnet may have left the queue between the two reads.
            return owned(sub, owner)
        time.sleep(sub.block_time())


def attempt(sub: bt.Subtensor, owner: bt.Wallet, most) -> int | None:
    """Wait for one slot and try for it."""
    netuid = owned(sub, owner)  # an earlier try may have gone through as the connection dropped
    if netuid is not None:
        return netuid
    if queued(sub, owner):
        return outcome(sub, owner, nonce(sub, owner), sub.block + LIFE)
    opens, head = opening(sub), sub.block
    if opens - EARLY > head:
        seconds = (opens - head) * sub.block_time()
        when = datetime.now() + timedelta(seconds=seconds)
        print(f"The next slot opens at block {opens}, about {when:%H:%M}. It is block {head} now.", flush=True)
        while (head := sub.block) < opens - EARLY:
            time.sleep(min(60, max(1, (opens - EARLY - head) * sub.block_time() / 2)))
        if opening(sub) != opens:
            return None
    price = sub.subnets.subnet_registration_cost()
    if price > most:
        print(f"It costs {price} right now, more than the {most} you agreed to. Waiting.", flush=True)
        time.sleep(10 * sub.block_time())
        return None
    netuid = owned(sub, owner)
    if netuid is not None:
        return netuid
    used = nonce(sub, owner)
    print("Trying for the slot.", flush=True)
    refused = send_at_opening(sub, owner, max(opens, head + 1), used)
    netuid = outcome(sub, owner, used, sub.block + LIFE)
    if netuid is None:
        if last_registration(sub) >= opens > 0:
            print("Somebody else got this slot. Nothing was spent. Trying the next one.", flush=True)
        else:
            print(f"Not accepted, and nothing was spent. The node said: {refused}", flush=True)
    return netuid


def create_subnet(connect: Callable[[], bt.Subtensor], owner: bt.Wallet, ask: bool) -> int:
    sub = connect()
    netuid = owned(sub, owner)
    if netuid is not None:
        print(f"This wallet already owns subnet {netuid}. Using it.", flush=True)
        return netuid
    most, funds = sub.subnets.subnet_registration_cost(), sub.balances.get(owner.coldkeypub.ss58_address)
    print(f"A new subnet costs {most}. This wallet holds {funds}.")
    if not queued(sub, owner):
        if funds <= most:
            raise SystemExit("That is not enough. Nothing was spent.")
        question = "Create one, as soon as a slot is free, for no more than that? Type yes: "
        if ask and input(question).strip().lower() != "yes":
            raise SystemExit("Nothing was spent.")
    while netuid is None:
        try:
            netuid = attempt(sub, owner, most)
        except (bt.BittensorError, OSError, TimeoutError) as error:
            print(f"Lost the connection ({type(error).__name__}). Connecting again.", flush=True)
            time.sleep(10)
            try:
                sub = connect()
            except (bt.BittensorError, OSError, TimeoutError):
                continue
    print(f"\n    NetUID {netuid}\n", flush=True)
    return netuid
