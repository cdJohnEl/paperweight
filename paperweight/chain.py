"""The few things Paperweight needs from Bittensor (SDK 11).

Locks are channel commitments: public, tied to a hotkey and dated by block.
They are read *as of the lock block*, so writing a new one later changes nothing.
"""

from __future__ import annotations

import os
import threading
import time

import bittensor as bt

from .protocol import Clock, Lock

CHANNEL = 80
TRIES = 10  # blocks to keep trying to send a round's weights
_sending = threading.Lock()  # one coldkey can sign for several hotkeys, one transaction at a time


class Chain:
    def __init__(self, netuid: int, network: str = "test", wallet: bt.Wallet | None = None):
        self.netuid = netuid
        self.wallet = wallet
        self.sub = bt.Subtensor(os.environ.get("PAPERWEIGHT_ENDPOINT", network))

        self.block_time = float(self.sub.block_time())

    def block(self) -> int:
        return self.sub.finalized_block

    def block_hash(self, block: int) -> str:
        info = self.sub.block_info(block)
        if info is None or not info.hash:
            raise RuntimeError(f"block {block} is not available from this node")
        return info.hash

    def uids(self) -> dict[str, int]:
        graph = self.sub.subnets.metagraph(netuid=self.netuid, commitments=False)
        return {n.hotkey: n.uid for n in graph.neurons}

    def lock(self, lock: Lock) -> None:
        """Miner side. The coldkey that owns the hotkey signs."""
        intent = bt.SetChannelCommitment(netuid=self.netuid, channel=CHANNEL, data=lock.encode())
        self._send(intent)

    def locks(self, clock: Clock) -> dict[str, tuple[int, Lock]]:
        """Every lock for this round: hotkey -> (block, lock)."""
        found = {}
        for hotkey in self.uids():
            record = self.sub.identity.channel_commitment(
                netuid=self.netuid, channel=CHANNEL, hotkey_ss58=hotkey, block=clock.lock_block
            )
            if record is None or not record.data:
                continue
            lock = Lock.decode(record.data)
            if lock and lock.round == clock.number and clock.start <= record.block <= clock.lock_block:
                found[hotkey] = (record.block, lock)
        return found

    def set_weights(self, weights: dict[int, float]) -> None:
        intent = bt.SetWeights(netuid=self.netuid, weights={u: w for u, w in weights.items() if w > 0})
        for left in reversed(range(TRIES)):
            try:
                return self._send(intent)
            except (RuntimeError, OSError, bt.BittensorError) as e:
                if not left:
                    raise
                print(f"The weights did not go in. Trying again. {e}", flush=True)
                time.sleep(self.block_time)

    def _send(self, intent) -> None:
        with _sending:
            result = self.sub.execute(intent, self.wallet)
        if not result.success:
            raise RuntimeError(f"the chain refused {intent.op}: {result}")
