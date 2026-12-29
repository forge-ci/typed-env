//! Typed, request-scoped zccache options. No global setters.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::ffi::OsStr;
use std::process::Command;

macro_rules! env_keys {
    ($($key:ident => ($name:literal, $default:literal, $flag:expr, $help:literal),)*) => {
        #[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
        pub enum Zccache { $($key,)* }

        impl Zccache {
            pub const ALL: &'static [Self] = &[$(Self::$key,)*];
            pub fn name(self) -> &'static str {
                match self { $(Self::$key => $name,)* }
            }
            fn default_value(self) -> bool {
                match self { $(Self::$key => $default,)* }
            }
            fn flag(self) -> Option<(&'static str, &'static str)> {
                match self { $(Self::$key => $flag.map(|flag| (flag, $help)),)* }
            }
        }
    }
}

// A closed subset makes it impossible to fabricate a grant in downstream code.
macro_rules! compiler_keys {
    ($($key:ident,)*) => {
        #[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
        pub enum CompilerKey { $($key,)* }
        impl TryFrom<Zccache> for CompilerKey {
            type Error = Zccache;
            fn try_from(key: Zccache) -> Result<Self, Self::Error> {
                match key {
                    $(Zccache::$key => Ok(Self::$key),)*
                    _ => Err(key),
                }
            }
        }
        impl From<CompilerKey> for Zccache {
            fn from(key: CompilerKey) -> Self {
                match key { $(CompilerKey::$key => Self::$key,)* }
            }
        }
    }
}

include!("generated.rs");

pub fn parse(raw: &str) -> Result<bool, &'static str> {
    match raw {
        "1" | "true" => Ok(true),
        "0" | "false" => Ok(false),
        _ => Err("expected 1, 0, true or false"),
    }
}

pub fn add_flags(mut cmd: clap::Command) -> clap::Command {
    for &key in Zccache::ALL {
        if let Some((name, help)) = key.flag() {
            cmd = cmd.arg(
                clap::Arg::new(name)
                    .long(name)
                    .help(help)
                    .value_parser(parse),
            );
        }
    }
    cmd
}

pub fn overrides(matches: &clap::ArgMatches) -> Vec<(Zccache, bool)> {
    Zccache::ALL
        .iter()
        .filter_map(|&key| {
            let (flag, _) = key.flag()?;
            matches.get_one::<bool>(flag).map(|&value| (key, value))
        })
        .collect()
}

pub struct Snapshot(BTreeMap<Zccache, bool>);

impl Snapshot {
    /// Call once before worker threads start.
    // Snapshot is the boundary that reads the process environment.
    #[cfg_attr(dylint_lib = "typed_env_lints", expect(raw_env_access))]
    pub fn capture(cli: &[(Zccache, bool)]) -> Result<Self, Vec<Zccache>> {
        Self::resolve(std::env::vars_os(), cli)
    }

    pub fn resolve<K: AsRef<OsStr>, V: AsRef<OsStr>>(
        pairs: impl IntoIterator<Item = (K, V)>,
        cli: &[(Zccache, bool)],
    ) -> Result<Self, Vec<Zccache>> {
        Self::resolve_for(pairs, cli, cfg!(windows))
    }

    /// Resolve an injected environment using the source system's case rules.
    pub fn resolve_for<K: AsRef<OsStr>, V: AsRef<OsStr>>(
        pairs: impl IntoIterator<Item = (K, V)>,
        cli: &[(Zccache, bool)],
        windows: bool,
    ) -> Result<Self, Vec<Zccache>> {
        let mut values: BTreeMap<_, _> = Zccache::ALL
            .iter()
            .map(|&key| (key, key.default_value()))
            .collect();
        let mut seen = BTreeSet::new();
        let mut errors = BTreeSet::new();
        for (name, raw) in pairs {
            let Some(name) = name.as_ref().to_str() else {
                continue;
            };
            let Some(&key) = Zccache::ALL
                .iter()
                .find(|key| name == key.name() || windows && name.eq_ignore_ascii_case(key.name()))
            else {
                continue;
            };
            if !seen.insert(key) {
                errors.insert(key);
            }
            if cli.iter().any(|(k, _)| *k == key) {
                continue;
            }
            match raw.as_ref().to_str().and_then(|s| parse(s).ok()) {
                Some(value) => {
                    values.insert(key, value);
                }
                None => {
                    errors.insert(key);
                }
            }
        }
        values.extend(cli.iter().copied());
        if errors.is_empty() {
            Ok(Self(values))
        } else {
            Err(errors.into_iter().collect())
        }
    }

    pub fn get(&self, key: Zccache) -> bool {
        self.0[&key]
    }
}

/// Compiler profile. Only schema-granted keys can be passed here.
///
/// ```compile_fail
/// use typed_env::{ChildEnv, Zccache};
/// ChildEnv::default().set(Zccache::Disable, true);
/// ```
#[derive(Default)]
pub struct ChildEnv(BTreeMap<CompilerKey, bool>);

impl ChildEnv {
    pub fn set(&mut self, key: CompilerKey, value: bool) {
        self.0.insert(key, value);
    }
    pub fn remove(&mut self, key: CompilerKey) {
        self.0.remove(&key);
    }
    pub fn pairs(&self) -> impl Iterator<Item = (&'static str, &'static str)> + '_ {
        self.0
            .iter()
            .map(|(&key, &value)| (Zccache::from(key).name(), if value { "1" } else { "0" }))
    }
    // ChildEnv owns replacement of the child process environment.
    #[cfg_attr(dylint_lib = "typed_env_lints", expect(raw_env_access))]
    pub fn apply(&self, command: &mut Command) {
        command.env_clear().envs(self.pairs());
    }
}

#[test]
fn windows_collisions_are_errors() {
    let pairs = [("zccache_disable", "1"), ("ZCCACHE_DISABLE", "0")];
    assert!(Snapshot::resolve_for(pairs, &[], true).is_err());
    assert!(
        !Snapshot::resolve_for(pairs, &[], false)
            .unwrap()
            .get(Zccache::Disable)
    );
}
