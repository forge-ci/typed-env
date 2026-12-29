#![feature(rustc_private, default_field_values)]

extern crate rustc_errors;
extern crate rustc_hir;
extern crate rustc_span;

use rustc_errors::DiagDecorator;
use rustc_hir::{def::Res, Expr, ExprKind};
use rustc_lint::{LateContext, LateLintPass, LintContext};

dylint_linting::declare_late_lint! {
    pub RAW_ENV_ACCESS,
    Deny,
    "route environment access through typed-env"
}

fn banned(path: &str) -> bool {
    let Some((owner, operation)) = path.rsplit_once("::") else {
        return false;
    };
    match owner {
        "std::env" => matches!(
            operation,
            "var" | "var_os" | "vars" | "vars_os" | "set_var" | "remove_var"
        ),
        "std::process::Command" | "tokio::process::Command" => matches!(
            operation,
            "env" | "envs" | "env_remove" | "env_clear" | "get_envs"
        ),
        _ => false,
    }
}

impl<'tcx> LateLintPass<'tcx> for RawEnvAccess {
    fn check_expr(&mut self, cx: &LateContext<'tcx>, expr: &'tcx Expr<'tcx>) {
        let id = match expr.kind {
            ExprKind::MethodCall(..) => cx.typeck_results().type_dependent_def_id(expr.hir_id),
            ExprKind::Path(ref path) => match cx.qpath_res(path, expr.hir_id) {
                Res::Def(_, id) => Some(id),
                _ => None,
            },
            _ => None,
        };
        let Some(id) = id else { return };
        let path = cx
            .get_def_path(id)
            .iter()
            .map(|part| part.as_str())
            .collect::<Vec<_>>()
            .join("::");
        if banned(&path) {
            cx.opt_span_lint(
                RAW_ENV_ACCESS,
                Some(expr.span),
                DiagDecorator(move |diag| {
                    diag.primary_message(format!(
                        "ENV-002: use Snapshot or ChildEnv instead of {path}"
                    ));
                }),
            );
        }
    }
}
#[test]
fn raw_access() {
    assert!(banned("std::env::var"));
    assert!(banned("std::process::Command::envs"));
    assert!(!banned("example::Command::env"));
}
