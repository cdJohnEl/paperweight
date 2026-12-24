import io
import zipfile

import pytest

from paperweight.bundle import BadBundle, Bundle
from paperweight.probes import SCREENS, Control, screens
from paperweight.protocol import Clock, Fetcher, Lock, Unopened, digest, manifest, open_lock

GOOD = Bundle({"index.html": b"<p>hi</p>"})


def publish(answers, hotkey="maker", round_number=7):
    raw = manifest(round_number, hotkey, answers)
    files = {f"http://m/{round_number}/manifest.json": raw}
    files |= {f"http://m/{round_number}/{p}.zip": b.to_zip() for p, b in answers.items()}

    def fetch(url, limit):
        if url not in files:
            raise OSError(url)
        return files[url]

    return Lock(round_number, digest(raw), "http://m"), files, fetch


def test_lock_survives_the_chain_and_fits():
    lock = Lock(7, "a" * 64, "https://miner.example:8080")
    assert Lock.decode(lock.encode()) == lock and len(lock.encode()) < 512
    for junk in ("", "pw1|7|zz|http://m", "pw1|x|" + "a" * 64 + "|http://m", "hello"):
        assert Lock.decode(junk) is None


def test_open_lock():
    lock, _, fetch = publish({"stall": GOOD})
    assert open_lock(lock, "maker", ["stall", "other"], fetch) == {"stall": GOOD}


def test_copying_someone_elses_lock_is_useless():
    lock, _, fetch = publish({"stall": GOOD})
    with pytest.raises(Unopened, match="another miner"):
        open_lock(lock, "thief", ["stall"], fetch)


def test_an_answer_cannot_be_swapped_after_the_lock():
    lock, files, fetch = publish({"stall": GOOD})
    files["http://m/7/stall.zip"] = Bundle({"index.html": b"<p>better</p>"}).to_zip()
    assert open_lock(lock, "maker", ["stall"], fetch) == {}
    files["http://m/7/manifest.json"] = manifest(7, "maker", {})
    with pytest.raises(Unopened, match="does not match"):
        open_lock(lock, "maker", ["stall"], fetch)


def test_private_addresses_are_refused():
    for url in ("http://127.0.0.1/x", "http://169.254.169.254/x", "http://10.0.0.1/x", "file:///etc/passwd"):
        with pytest.raises(Unopened):
            Fetcher().get(url, 10)


def test_unsafe_archives_are_refused():
    for name in ("../x.html", "/x.html", "a/../x.html", "run.exe"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("index.html", "x")
            z.writestr(name, "x")
        with pytest.raises(BadBundle):
            Bundle.from_zip(buf.getvalue())
    with pytest.raises(BadBundle):
        Bundle.from_zip(b"not a zip")


def test_clock():
    clock = Clock.at(725)
    assert (clock.number, clock.start, clock.lock_block, clock.seed_block) == (2, 720, 960, 963)


def test_checks_depend_on_the_block_and_agree_between_validators():
    controls = [Control("button", str(i)) for i in range(12)]
    draw = lambda h: [(s, s.steps(controls)) for s in screens(h, "stall")]
    assert draw("0xAA") == draw("0xaa")
    assert len({str(draw(hex(i))) for i in range(50)}) == 50


def test_every_width_from_small_phone_to_full_hd_can_be_drawn():
    ranges = sorted(widths for _, widths, _, _ in SCREENS)
    assert ranges[0][0] == 320 and ranges[-1][1] == 1920
    assert all(a[1] + 1 == b[0] for a, b in zip(ranges, ranges[1:]))
