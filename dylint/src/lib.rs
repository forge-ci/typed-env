#![feature(rustc_private, default_field_values)]

extern crate rustc_errors;
extern crate rustc_hir;
extern crate rustc_lint;
extern crate rustc_middle;
extern crate rustc_session;
extern crate rustc_span;

use rustc_errors::DiagDecorator;
use rustc_hir::{def::Res, AmbigArg, Expr, ExprKind, LetStmt, Pat, Ty, TyKind};
use rustc_lint::{LateContext, LateLintPass, LintContext, LintStore};
use rustc_middle::ty::{self, Ty as MiddleTy};
use rustc_session::{declare_lint, declare_lint_pass, Session};
use rustc_span::Span;

dylint_linting::dylint_library!();

declare_lint! {
    pub RAW_ENV_ACCESS,
    Deny,
    "route environment access through typed-env"
}

declare_lint! {
    pub BAN_STD_PATHBUF,
    Deny,
    "ban std::path::PathBuf (explicit and inferred) across typed-env (forge-ci/soldr#5846)"
}

declare_lint_pass!(RawEnvAccess => [RAW_ENV_ACCESS]);
declare_lint_pass!(BanStdPathbuf => [BAN_STD_PATHBUF]);

#[no_mangle]
pub fn register_lints(_sess: &Session, lint_store: &mut LintStore) {
    lint_store.register_lints(&[RAW_ENV_ACCESS, BAN_STD_PATHBUF]);
    lint_store.register_late_lint_pass(Box::new(|_| Box::new(RawEnvAccess)));
    lint_store.register_late_lint_pass(Box::new(|_| Box::new(BanStdPathbuf)));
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

fn is_std_pathbuf_path(path: &str) -> bool {
    path == "std::path::PathBuf" || path.starts_with("std::path::PathBuf::")
}

fn def_path_string(cx: &LateContext<'_>, id: rustc_hir::def_id::DefId) -> String {
    cx.get_def_path(id)
        .iter()
        .map(|part| part.as_str())
        .collect::<Vec<_>>()
        .join("::")
}

fn middle_ty_contains_pathbuf<'tcx>(cx: &LateContext<'tcx>, ty: MiddleTy<'tcx>) -> bool {
    ty.walk().any(|arg| {
        let Some(inner) = arg.as_type() else {
            return false;
        };
        match inner.kind() {
            ty::Adt(adt_def, _) => is_std_pathbuf_path(&def_path_string(cx, adt_def.did())),
            _ => false,
        }
    })
}

fn emit_ban_pathbuf(cx: &LateContext<'_>, span: Span) {
    cx.opt_span_lint(
        BAN_STD_PATHBUF,
        Some(span),
        DiagDecorator(|diag| {
            diag.primary_message(
                "PATH-001: use NormalizedPath instead of std::path::PathBuf (forge-ci/soldr#5846)",
            );
        }),
    );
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
        let path = def_path_string(cx, id);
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

impl<'tcx> LateLintPass<'tcx> for BanStdPathbuf {
    fn check_ty(&mut self, cx: &LateContext<'tcx>, ty: &'tcx Ty<'tcx, AmbigArg>) {
        if let TyKind::Path(qpath) = ty.kind {
            if let Res::Def(_, id) = cx.qpath_res(&qpath, ty.hir_id) {
                if is_std_pathbuf_path(&def_path_string(cx, id)) {
                    emit_ban_pathbuf(cx, ty.span);
                }
            }
        }
    }

    fn check_expr(&mut self, cx: &LateContext<'tcx>, expr: &'tcx Expr<'tcx>) {
        if let ExprKind::Path(ref qpath) = expr.kind {
            if let Res::Def(_, id) = cx.qpath_res(qpath, expr.hir_id) {
                if is_std_pathbuf_path(&def_path_string(cx, id)) {
                    emit_ban_pathbuf(cx, expr.span);
                    return;
                }
            }
        }
        if let Some(ty) = cx.typeck_results().expr_ty_opt(expr) {
            if middle_ty_contains_pathbuf(cx, ty) {
                emit_ban_pathbuf(cx, expr.span);
            }
        }
    }

    fn check_pat(&mut self, cx: &LateContext<'tcx>, pat: &'tcx Pat<'tcx>) {
        if let Some(ty) = cx.typeck_results().node_type_opt(pat.hir_id) {
            if middle_ty_contains_pathbuf(cx, ty) {
                emit_ban_pathbuf(cx, pat.span);
            }
        }
    }

    fn check_local(&mut self, cx: &LateContext<'tcx>, local: &'tcx LetStmt<'tcx>) {
        if let Some(ty) = cx.typeck_results().node_type_opt(local.hir_id) {
            if middle_ty_contains_pathbuf(cx, ty) {
                emit_ban_pathbuf(cx, local.span);
            }
        }
    }
}

#[test]
fn raw_access() {
    assert!(banned("std::env::var"));
    assert!(banned("std::process::Command::envs"));
    assert!(!banned("example::Command::env"));
}

#[test]
fn pathbuf_def_path_matching() {
    assert!(is_std_pathbuf_path("std::path::PathBuf"));
    assert!(is_std_pathbuf_path("std::path::PathBuf::from"));
    assert!(is_std_pathbuf_path("std::path::PathBuf::new"));
    assert!(!is_std_pathbuf_path("std::path::Path"));
    assert!(!is_std_pathbuf_path("crate::NormalizedPath"));
}
