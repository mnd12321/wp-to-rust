use econmingle::{app, db};
use std::time::Duration;

#[tokio::main(worker_threads = 3)]
async fn main() {
    if std::env::args().nth(1).as_deref() == Some("--build-id") {
        println!("{}", option_env!("ECON_RELEASE").unwrap_or("local"));
        return;
    }
    if std::env::args().nth(1).as_deref() == Some("--stage-media") {
        if !econmingle::transfer::stage().await {
            std::process::exit(2)
        }
        println!("objects verified");
        return;
    }
    let pool = db::pool();
    for run in 0..15 {
        if let Ok(client) = pool.get().await {
            if client
                .simple_query("SELECT 1 FROM articles LIMIT 0")
                .await
                .is_ok()
            {
                break;
            }
        }
        if run == 14 {
            panic!("isolated database is not ready")
        }
        tokio::time::sleep(Duration::from_secs(1)).await;
    }
    if std::env::args().nth(1).as_deref() == Some("--reader-proof") {
        if econmingle::reader_http_check(pool).await.is_err() {
            eprintln!("offline request proof unavailable");
            std::process::exit(2)
        }
        return;
    }
    if let Some(mode @ ("--figure-proof" | "--release-archive")) =
        std::env::args().nth(1).as_deref()
    {
        if econmingle::archive_proof(&pool, mode == "--figure-proof")
            .await
            .is_err()
        {
            eprintln!("release archive unavailable");
            std::process::exit(2)
        }
        return;
    }
    if std::env::args().nth(1).as_deref() == Some("--release-proof") {
        match econmingle::release_proof(&pool).await {
            Ok(proof) => println!("{proof}"),
            Err(_) => {
                eprintln!("release proof unavailable");
                std::process::exit(2)
            }
        }
        return;
    }
    if std::env::args().nth(1).as_deref() == Some("--enroll-media") {
        db::enroll_legacy(&pool)
            .await
            .expect("media integrity enrollment failed");
        return;
    }
    if std::env::args_os().len() != 1 {
        eprintln!("unrecognized server mode");
        std::process::exit(2);
    }
    let worker = pool.clone();
    tokio::spawn(async move {
        let mut interval = tokio::time::interval(Duration::from_secs(3));
        loop {
            interval.tick().await;
            for _ in 0..12 {
                match db::publish_due(&worker).await {
                    Ok(true) => {}
                    Ok(false) => break,
                    Err(_) => {
                        eprintln!("scheduled release delayed");
                        break;
                    }
                }
            }
        }
    });
    let incoming = pool.clone();
    tokio::spawn(async move {
        let mut interval = tokio::time::interval(Duration::from_secs(3));
        loop {
            interval.tick().await;
            for _ in 0..8 {
                match econmingle::capture_mail(&incoming).await {
                    Ok(true) => {}
                    Ok(false) => break,
                    Err(_) => {
                        eprintln!("local inquiry queue deferred");
                        break;
                    }
                }
            }
        }
    });
    for endpoint in ["purge", "indexnow"] {
        let jobs = pool.clone();
        tokio::spawn(async move {
            let mut every = tokio::time::interval(Duration::from_secs(1));
            every.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            loop {
                every.tick().await;
                if econmingle::record_local(&jobs, endpoint).await.is_err() {
                    eprintln!("local change queue deferred");
                }
            }
        });
    }
    let listener = tokio::net::TcpListener::bind("0.0.0.0:4280")
        .await
        .expect("listen");
    axum::serve(listener, app(pool))
        .with_graceful_shutdown(async {
            let mut term =
                tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
                    .expect("SIGTERM");
            tokio::select! {_=term.recv()=>(),_=tokio::signal::ctrl_c()=>()}
        })
        .await
        .expect("HTTP server");
}
