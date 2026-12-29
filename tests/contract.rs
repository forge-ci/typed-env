use typed_env::{ChildEnv, CompilerKey, Snapshot, Zccache};

#[test]
fn two_clients_never_share_settings() {
    for enabled in [true, false] {
        let mut child = ChildEnv::default();
        child.set(CompilerKey::CacheTestBins, enabled);
        let result = Snapshot::resolve(child.pairs(), &[]).unwrap();
        assert_eq!(result.get(Zccache::CacheTestBins), enabled);
        assert!(!result.get(Zccache::Disable));
    }
}

#[test]
fn shared_vectors_and_round_trip() {
    for row in include_str!("../vectors/boolean.tsv").lines() {
        let (raw, expected) = row.split_once('\t').unwrap();
        let result = Snapshot::resolve([("ZCCACHE_CACHE_TEST_BINS", raw)], &[]);
        if expected == "error" {
            assert!(result.is_err(), "{raw:?}");
        } else {
            let mut child = ChildEnv::default();
            child.set(
                CompilerKey::CacheTestBins,
                result.unwrap().get(Zccache::CacheTestBins),
            );
            let snapshot = Snapshot::resolve(child.pairs(), &[]).unwrap();
            assert_eq!(snapshot.get(Zccache::CacheTestBins), expected == "true");
        }
    }
}

#[test]
fn rejects_all_invalid_values_without_echoing_them() {
    let errors = Snapshot::resolve(
        Zccache::ALL.iter().map(|key| (key.name(), "sensitive")),
        &[],
    );
    assert_eq!(errors.err().unwrap(), Zccache::ALL);
}

#[test]
// Inspect the resulting command directly to test ChildEnv replacement.
#[cfg_attr(dylint_lib = "typed_env_lints", expect(raw_env_access))]
fn cli_wins_and_child_is_cleared() {
    let cli = typed_env::add_flags(clap::Command::new("test"))
        .try_get_matches_from(["test", "--disable", "true"])
        .unwrap();
    let snapshot =
        Snapshot::resolve([("ZCCACHE_DISABLE", "bad")], &typed_env::overrides(&cli)).unwrap();
    assert!(snapshot.get(Zccache::Disable));
    let mut command = std::process::Command::new("never-run");
    let mut child = ChildEnv::default();
    child.set(CompilerKey::CacheTestBins, false);
    child.apply(&mut command);
    assert_eq!(command.get_envs().count(), 1);
    child.remove(CompilerKey::CacheTestBins);
    child.apply(&mut command);
    assert_eq!(command.get_envs().count(), 0);
}

#[cfg(unix)]
#[test]
fn non_unicode_is_invalid_only_for_a_known_boolean() {
    use std::os::unix::ffi::OsStrExt;
    let bytes = std::ffi::OsStr::from_bytes(&[0xff]);
    assert!(Snapshot::resolve([("OTHER", bytes)], &[]).is_ok());
    assert!(Snapshot::resolve([("ZCCACHE_DISABLE", bytes)], &[]).is_err());
}
