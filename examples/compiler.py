"""Extend the caller's CLI and pass a typed setting to one compiler child."""

import argparse

from typed_env import ChildEnv, Snapshot, Zccache, add_flags

parser = argparse.ArgumentParser()
parser.add_argument("--project", default="demo")
add_flags(parser)
args = parser.parse_args()

settings = Snapshot.capture(args)
child = ChildEnv()
key = Zccache.CACHE_TEST_BINS
child.set(key, settings.get(key))
print(args.project, child.export())
