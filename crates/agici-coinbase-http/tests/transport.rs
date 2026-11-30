//! The transport against a local mock server (ADR-0093): the Rust counterpart of the HTTP cases in
//! `apps/api/tests/unit/marketdata/test_coinbase_exchange.py`.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use agici_coinbase_http::{Category, CoinbaseClient, classify_status, seconds};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

const T0: i64 = 1_767_225_600;

#[derive(Clone)]
struct Reply {
    status: u16,
    headers: Vec<(&'static str, &'static str)>,
    body: String,
    delay: Duration,
}

fn ok(body: &str) -> Reply {
    Reply {
        status: 200,
        headers: vec![],
        body: body.to_string(),
        delay: Duration::ZERO,
    }
}

/// Serve `replies` in order (the last repeats); returns the base URL and the raw requests seen.
async fn serve(replies: Vec<Reply>) -> (String, Arc<Mutex<Vec<String>>>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}", listener.local_addr().unwrap());
    let seen = Arc::new(Mutex::new(Vec::new()));
    let log = seen.clone();
    tokio::spawn(async move {
        let mut n = 0;
        loop {
            let Ok((mut socket, _)) = listener.accept().await else {
                return;
            };
            let reply = replies[n.min(replies.len() - 1)].clone();
            n += 1;
            let log = log.clone();
            tokio::spawn(async move {
                let mut buf = vec![0_u8; 8192];
                let mut read = 0;
                loop {
                    let Ok(got) = socket.read(&mut buf[read..]).await else {
                        return;
                    };
                    if got == 0 {
                        return;
                    }
                    read += got;
                    if buf[..read].windows(4).any(|w| w == b"\r\n\r\n") {
                        break;
                    }
                }
                log.lock()
                    .unwrap()
                    .push(String::from_utf8_lossy(&buf[..read]).to_string());
                tokio::time::sleep(reply.delay).await;
                let mut head = format!(
                    "HTTP/1.1 {} X\r\nContent-Length: {}\r\nConnection: close\r\ncontent-type: application/json\r\n",
                    reply.status,
                    reply.body.len()
                );
                for (k, v) in &reply.headers {
                    head.push_str(&format!("{k}: {v}\r\n"));
                }
                head.push_str("\r\n");
                let _ = socket.write_all(head.as_bytes()).await;
                let _ = socket.write_all(reply.body.as_bytes()).await;
                let _ = socket.shutdown().await;
            });
        }
    });
    (url, seen)
}

fn client(url: &str) -> CoinbaseClient {
    CoinbaseClient::new(url, Duration::from_secs(5)).unwrap()
}

async fn fetch(
    c: &CoinbaseClient,
    product: &str,
    minutes: i64,
) -> Result<agici_coinbase_http::Fetched, agici_coinbase_http::FetchError> {
    c.fetch_bars(
        product,
        60,
        seconds(T0),
        seconds(T0 + minutes * 60),
        seconds(T0 + 10_000_000),
        90,
    )
    .await
}

#[tokio::test]
async fn it_asks_for_each_window_and_maps_the_bars() {
    let body = format!(
        "[[{}, 99, 103, 100, 102.5, 3.25],[{T0}, 99, 102, 100, 101, 1]]",
        T0 + 60
    );
    let (url, seen) = serve(vec![ok(&body)]).await;
    let got = fetch(&client(&url), "btc-usd", 10).await.unwrap();

    assert_eq!(got.request_count, 1);
    assert_eq!(
        got.bars.iter().map(|b| b.start_ns).collect::<Vec<_>>(),
        [seconds(T0), seconds(T0 + 60)]
    );
    assert_eq!(got.rejected, 0);
    let request = seen.lock().unwrap()[0].clone();
    assert!(request.starts_with(
        "GET /products/BTC-USD/candles?granularity=60&start=2026-01-01T00:00:00Z&end=2026-01-01T00:09:59Z "
    ), "{request}");
    let lower = request.to_lowercase();
    assert!(lower.contains("user-agent: trading-platform-research/0.1"));
    assert!(
        !lower.contains("authorization")
            && !lower.contains("cb-access")
            && !lower.contains("cookie")
    );
}

#[tokio::test]
async fn a_long_range_is_several_requests_and_a_repeated_bucket_is_one_bar() {
    let first = format!("[[{}, 99, 102, 100, 101, 1]]", T0 + 299 * 60);
    let second = format!(
        "[[{}, 99, 102, 100, 101, 1],[{}, 99, 102, 100, 101, 1]]",
        T0 + 300 * 60,
        T0 + 300 * 60
    );
    let (url, seen) = serve(vec![ok(&first), ok(&second)]).await;
    let got = fetch(&client(&url), "BTC-USD", 400).await.unwrap();
    assert_eq!(got.request_count, 2);
    assert_eq!(seen.lock().unwrap().len(), 2);
    assert_eq!(got.bars.len(), 2, "the repeated bucket is one bar");
}

#[tokio::test]
async fn http_failures_are_classified_like_the_adapter() {
    for (status, category, after) in [
        (429, Category::RateLimit, Some(3.0)),
        (404, Category::NotFound, None),
        (400, Category::InvalidRequest, None),
        (403, Category::Auth, None),
        (503, Category::Transient, Some(3.0)),
    ] {
        let reply = Reply {
            status,
            headers: vec![("retry-after", "3")],
            body: "nope".into(),
            delay: Duration::ZERO,
        };
        let (url, _) = serve(vec![reply]).await;
        let error = fetch(&client(&url), "BTC-USD", 10).await.unwrap_err();
        assert_eq!(
            (error.category, error.http_status, error.retry_after_seconds),
            (category, Some(status), after)
        );
        assert_eq!(
            error.category.retryable(),
            matches!(category, Category::RateLimit | Category::Transient)
        );
    }
}

#[tokio::test]
async fn timeouts_and_refused_connections_are_transient() {
    let slow = Reply {
        delay: Duration::from_secs(3),
        ..ok("[]")
    };
    let (url, _) = serve(vec![slow]).await;
    let impatient = CoinbaseClient::new(&url, Duration::from_millis(200)).unwrap();
    let error = fetch(&impatient, "BTC-USD", 10).await.unwrap_err();
    assert_eq!(
        (error.category, error.message.as_str()),
        (Category::Transient, "request timed out")
    );

    let error = fetch(&client("http://127.0.0.1:1"), "BTC-USD", 10)
        .await
        .unwrap_err();
    assert_eq!(error.category, Category::Transient);
    assert!(
        !error.message.contains("127.0.0.1"),
        "no URL in an error: {error}"
    );
}

#[tokio::test]
async fn garbage_is_a_parse_or_schema_error() {
    for (body, category) in [
        ("<html>", Category::Parse),
        (r#"{"message": "hi"}"#, Category::Schema),
        ("[[1, 2]]", Category::Schema),
        (r#"[[1700000000, "x", 1, 1, 1, 1]]"#, Category::Unknown),
    ] {
        let (url, _) = serve(vec![ok(body)]).await;
        let error = fetch(&client(&url), "BTC-USD", 10).await.unwrap_err();
        assert_eq!(error.category, category, "{body}");
    }
}

#[tokio::test]
async fn a_bad_request_is_refused_before_any_network_call() {
    let (url, seen) = serve(vec![ok("[]")]).await;
    let c = client(&url);
    for product in ["", "../etc", "BTC USD", "BTC/USD", "btc_usd"] {
        assert_eq!(
            fetch(&c, product, 10).await.unwrap_err().category,
            Category::InvalidRequest,
            "{product:?}"
        );
    }
    let odd = c
        .fetch_bars("BTC-USD", 61, 0, 600, 0, 90)
        .await
        .unwrap_err();
    assert_eq!(odd.category, Category::InvalidRequest);
    assert!(seen.lock().unwrap().is_empty(), "nothing was requested");
}

#[test]
fn classify_status_is_silent_below_400() {
    assert!(classify_status(200, None).is_none() && classify_status(399, Some("1")).is_none());
}

/// Run by hand: `cargo test -p agici-coinbase-http -- --ignored`. A read-only call to the public service.
#[tokio::test]
#[ignore = "calls the live public Coinbase API"]
async fn the_live_public_service_answers() {
    let c = CoinbaseClient::new(agici_coinbase_http::BASE_URL, Duration::from_secs(15)).unwrap();
    let now = agici_coinbase_http::now_ns() / 1_000_000_000 / 60 * 60;
    let got = c
        .fetch_bars(
            "BTC-USD",
            60,
            seconds(now - 3600),
            seconds(now),
            agici_coinbase_http::now_ns(),
            90,
        )
        .await
        .unwrap();
    println!("live: {} bars, {} rejected", got.bars.len(), got.rejected);
    assert!(got.bars.len() > 30 && got.rejected == 0);
}
