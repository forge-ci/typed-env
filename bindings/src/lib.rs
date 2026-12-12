//! Python transport only. All policy lives in typed_env.
use std::collections::BTreeMap;
use std::ffi::OsString;

use pyo3::exceptions::{PyPermissionError, PyValueError};
use pyo3::prelude::*;
use typed_env::{ChildEnv, CompilerKey, Snapshot, Zccache};

fn key(name: &str) -> PyResult<Zccache> {
    Zccache::ALL
        .iter()
        .copied()
        .find(|k| k.name() == name)
        .ok_or_else(|| PyValueError::new_err("unknown environment key"))
}

fn grant(name: &str) -> PyResult<CompilerKey> {
    CompilerKey::try_from(key(name)?).map_err(|_| PyPermissionError::new_err("no compiler grant"))
}

#[pyfunction]
fn parse(raw: &str) -> PyResult<bool> {
    typed_env::parse(raw).map_err(PyValueError::new_err)
}

#[pyclass(frozen, name = "Snapshot")]
struct PySnapshot(Snapshot);

#[pymethods]
impl PySnapshot {
    #[new]
    fn new(
        source: Option<Vec<(OsString, OsString)>>,
        cli: Vec<(String, bool)>,
        windows: bool,
    ) -> PyResult<Self> {
        let overrides = cli
            .iter()
            .map(|(name, value)| Ok((key(name)?, *value)))
            .collect::<PyResult<Vec<_>>>()?;
        let settings = match source {
            None => Snapshot::capture(&overrides),
            Some(pairs) => Snapshot::resolve_for(pairs, &overrides, windows),
        };
        settings.map(Self).map_err(|errors| {
            let mut names: Vec<_> = errors.into_iter().map(Zccache::name).collect();
            names.sort_unstable();
            PyValueError::new_err(names.join(", "))
        })
    }

    fn get(&self, name: &str) -> PyResult<bool> {
        Ok(self.0.get(key(name)?))
    }
}

#[pyclass(name = "ChildEnv")]
struct PyChild(ChildEnv);

#[pymethods]
impl PyChild {
    #[new]
    fn new() -> Self {
        Self(ChildEnv::default())
    }

    fn set(&mut self, name: &str, value: bool) -> PyResult<()> {
        self.0.set(grant(name)?, value);
        Ok(())
    }

    fn remove(&mut self, name: &str) -> PyResult<()> {
        self.0.remove(grant(name)?);
        Ok(())
    }

    fn export(&self) -> BTreeMap<&'static str, &'static str> {
        self.0.pairs().collect()
    }
}

#[pymodule]
fn _native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_class::<PySnapshot>()?;
    module.add_class::<PyChild>()?;
    module.add_function(wrap_pyfunction!(parse, module)?)?;
    Ok(())
}
