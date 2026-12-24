//! A dedicated reader process with its own peer identity. No desk, draft, upload,
//! notification, or scheduling services. Only the isolated trial is enabled.
use axum::{
    extract::Request,
    http::{Method, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
};
use deadpool_postgres::{Manager, Pool};
use std::time::Duration;
use tokio_postgres::{Config, NoTls};

async fn read_only(req: Request, next: Next) -> Response {
    if !matches!(*req.method(), Method::GET | Method::HEAD) {
        return StatusCode::METHOD_NOT_ALLOWED.into_response();
    }
    next.run(req).await
}

fn private_namespace() -> bool {
    std::path::Path::new("/.dockerenv").is_file()
        && std::fs::read_to_string("/proc/self/status").is_ok_and(|s| {
            s.lines()
                .any(|line| line.split_whitespace().eq(["Uid:", "33", "33", "33", "33"]))
        })
        && std::fs::read_to_string("/proc/net/route").is_ok_and(|s| s.lines().count() == 1)
        && std::fs::read_dir("/sys/class/net").is_ok_and(|mut items| {
            items.all(|x| {
                x.is_ok_and(|i| {
                    if !i.path().is_dir() || i.file_name() == "lo" {
                        return true;
                    }
                    std::fs::read_to_string(i.path().join("flags")).is_ok_and(|s| {
                        u32::from_str_radix(s.trim().trim_start_matches("0x"), 16)
                            .is_ok_and(|n| n & 1 == 0)
                    })
                })
            })
        })
}

async fn allow(pool: &Pool) -> bool {
    let Ok(db) = pool.get().await else {
        return false;
    };
    let q = include_str!("reader_access.sql");
    db.query_one(q, &[])
        .await
        .is_ok_and(|r| r.try_get::<_, bool>(0).unwrap_or(false))
}
#[tokio::main(worker_threads = 3)]
async fn main() {
    let mut args = std::env::args().skip(1);
    let mode = args.next().unwrap_or_default();
    if args.next().is_some()
        || !matches!(
            mode.as_str(),
            "--isolated-test" | "--isolated-proof" | "--isolated-stories"
        )
        || !private_namespace()
    {
        eprintln!("An isolated reader namespace is required");
        std::process::exit(2);
    }
    let mut cfg = Config::new();
    cfg.host_path("/var/run/postgresql")
        .user("econ_reader")
        .dbname("econdev");
    let pool = Pool::builder(Manager::new(cfg, NoTls))
        .max_size(8)
        .build()
        .expect("reader pool");
    if !allow(&pool).await {
        eprintln!("Reader role or access policy mismatch");
        std::process::exit(2);
    }
    if mode == "--isolated-proof" {
        if econmingle::reader_http_check(pool).await.is_err() {
            std::process::exit(2)
        }
        return;
    }
    if mode == "--isolated-stories" {
        if econmingle::archive_proof(&pool, false).await.is_err() {
            std::process::exit(2)
        }
        return;
    }
    let Ok(router) = econmingle::reader_router(pool).await else {
        eprintln!("No validated publisher configuration");
        std::process::exit(2);
    };
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", 18081))
        .await
        .expect("loopback");
    axum::serve(listener, router.layer(middleware::from_fn(read_only)))
        .with_graceful_shutdown(tokio::time::sleep(Duration::from_secs(300)))
        .await
        .expect("reader");
}
