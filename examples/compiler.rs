use typed_env::{ChildEnv, CompilerKey, Snapshot, Zccache};

fn main() {
    let settings = Snapshot::resolve([("ZCCACHE_CACHE_TEST_BINS", "true")], &[]).unwrap();
    let mut child = ChildEnv::default();
    child.set(
        CompilerKey::CacheTestBins,
        settings.get(Zccache::CacheTestBins),
    );
    println!("{:?}", child.pairs().collect::<Vec<_>>());
}
