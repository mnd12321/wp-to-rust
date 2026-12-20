//! Test-only HTTPS upstream. It cannot start against a writable desk or a
//! container with a non-loopback interface that is up. No scheduler or notification worker.
use axum::{
    extract::Request,
    http::{Method, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
};
use std::time::Duration;

async fn read_only(req: Request, next: Next) -> Response {
    if !matches!(*req.method(), Method::GET | Method::HEAD) {
        return StatusCode::METHOD_NOT_ALLOWED.into_response();
    }
    next.run(req).await
}

#[tokio::main(worker_threads = 2)]
async fn main() {
    assert_eq!(
        std::env::args().skip(1).collect::<Vec<_>>(),
        ["--isolated-test"]
    );
    assert!(std::path::Path::new("/.dockerenv").is_file());
    // Some kernels show dormant tunnel devices and non-interface files even
    // with --network=none. Check IFF_UP and IPv4 routes independently.
    let mut loopback = false;
    for item in std::fs::read_dir("/sys/class/net").unwrap() {
        let link = item.unwrap();
        if !link.path().is_dir() {
            continue;
        }
        let raw = std::fs::read_to_string(link.path().join("flags")).unwrap();
        let flags = u32::from_str_radix(raw.trim().strip_prefix("0x").unwrap(), 16).unwrap();
        if flags & 1 != 0 {
            assert_eq!(link.file_name(), "lo");
            loopback = true;
        }
    }
    assert!(loopback);
    assert_eq!(
        std::fs::read_to_string("/proc/net/route")
            .unwrap()
            .lines()
            .count(),
        1
    );
    let pool = econmingle::db::pool();
    {
        let client = pool.get().await.unwrap();
        let ok: bool = client
            .query_one(
                "SELECT current_database()='econdev' AND current_user='newsroom'
             AND current_setting('listen_addresses')=''
             AND current_setting('transaction_read_only')='on'
             AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
                  WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
                    AND has_table_privilege(current_user,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE'))
             AND NOT EXISTS(SELECT FROM staff_accounts)
             AND NOT EXISTS(SELECT FROM inquiries)",
                &[],
            )
            .await
            .unwrap()
            .get(0);
        assert!(ok, "requires an isolated reader copy");
    }
    let router = econmingle::reader_router(pool)
        .await
        .unwrap()
        .layer(middleware::from_fn(read_only));
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", 18081))
        .await
        .unwrap();
    axum::serve(listener, router)
        .with_graceful_shutdown(tokio::time::sleep(Duration::from_secs(300)))
        .await
        .unwrap();
}
