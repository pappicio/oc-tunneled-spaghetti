#!/usr/bin/env python3
"""usage: models.py DIR      Downloads the weights of the two PrintGuard models into DIR, if they are not there yet.
They are the files of the oc-spaghetti repository, always the same commit, checked with their SHA-256."""
import hashlib
import os
import sys
import time
import urllib.request

FROM = os.environ.get("OC_MODELS_FROM", "https://raw.githubusercontent.com/pappicio/oc-spaghetti/5b94e24d0eec44db4ced792d0c567bc5fdbe5802/models/")
FILES = (("light.bin", 9927228, "e74ce1920c1dd9e82821a9ce5612ca5f775693433284afb16bf5cb2b01678a07"),
         ("standard.bin", 13499524, "908c39e1841bb927824d2795b7306fc443aaa2a77a00a87ad03e22c8c1fd8184"))


def good(path, digest):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest() == digest
    except OSError:
        return False


def download(name, size, digest, path):
    part, done, shown, live = path + ".part", 0, 0.0, sys.stdout.isatty()
    start = time.monotonic()
    try:
        # 30 seconds without a byte: an error, never a wait without an end
        with urllib.request.urlopen(FROM + name, timeout=30) as r, open(part, "wb") as f:
            while done <= size:
                block = r.read(65536)
                if not block:
                    break
                f.write(block)
                done += len(block)
                now = time.monotonic()
                if live and (now - shown > 0.3 or done == size):
                    shown = now
                    print("\r  %-13s %3d %%  %4.1f of %.1f MB  %5.0f KB/s " % (
                        name, done * 100 // size, done / 1e6, size / 1e6, done / 1000 / max(now - start, 0.01)), end="", flush=True)
        if not good(part, digest):
            raise OSError("incomplete or not the right file (%d bytes of %d)" % (done, size))
        os.replace(part, path)
    finally:
        if live:
            print()
        if os.path.exists(part):
            os.remove(part)


def main():
    os.makedirs(sys.argv[1], exist_ok=True)
    for name, size, digest in FILES:
        path = os.path.join(sys.argv[1], name)
        if good(path, digest):
            continue
        for attempt in (1, 2, 3):
            try:
                download(name, size, digest, path)
                break
            except (OSError, ValueError) as e:
                print("  %s: %s%s" % (name, e, "" if attempt == 3 else ". Again..."), flush=True)
                if attempt == 3:
                    return 1
                time.sleep(2)
    print("[OK] PrintGuard models: in place.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
