use axum::{
    Router,
    body::Bytes,
    extract::{Path as AxumPath, State},
    http::{HeaderMap, HeaderValue, StatusCode, header},
    response::{IntoResponse, Response},
    routing::get,
};
use serde_json::{Value, json};
use std::{
    path::PathBuf,
    sync::{Arc, Mutex},
    time::Duration,
};

#[derive(Clone)]
struct App {
    fleet: crate::fleet::Fleet,
    config: Arc<Mutex<Value>>,
    path: PathBuf,
    token: String,
}

pub fn router(fleet: crate::fleet::Fleet, config: Value, path: PathBuf) -> Router {
    router_with_token(fleet, config, path, None)
}

pub fn router_with_token(
    fleet: crate::fleet::Fleet,
    config: Value,
    path: PathBuf,
    override_token: Option<String>,
) -> Router {
    let token = override_token.unwrap_or_else(|| {
        config
            .get("web")
            .and_then(|v| v.get("token"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned()
    });
    let app = App {
        fleet,
        config: Arc::new(Mutex::new(config)),
        path,
        token,
    };
    Router::new()
        .route("/", get(get_route))
        .route("/{*path}", get(get_route).post(post_route))
        .with_state(app)
}

async fn get_route(State(app): State<App>, uri: axum::http::Uri, headers: HeaderMap) -> Response {
    let path = uri.path();
    let query = uri.query().unwrap_or("");
    let query_token = url::form_urlencoded::parse(query.as_bytes())
        .find(|(k, _)| k == "token")
        .map(|(_, v)| v.into_owned())
        .unwrap_or_default();
    if !app.token.is_empty() && same(&app.token, &query_token) {
        return redirect("/", Some(cookie(&app.token)));
    }
    if matches!(path, "/login" | "/ui.css" | "/icon.svg" | "/robots.txt")
        || path.starts_with("/fonts/")
    {
        return asset(path)
            .map(asset_response)
            .unwrap_or_else(|| text_response(StatusCode::NOT_FOUND, "нет такого файла"));
    }
    if !granted(&app, &headers, &query_token) {
        return refuse(path);
    }
    if let Some(asset) = asset(path) {
        return asset_response(asset);
    }
    match path {
        "/" | "/index.html" => asset_response(asset("/index.html").unwrap()),
        "/api/state" => match state(&app) {
            Ok(v) => json_response(StatusCode::OK, v, None),
            Err(_) => text_response(
                StatusCode::INTERNAL_SERVER_ERROR,
                "не читается список аккаунтов",
            ),
        },
        "/api/accounts" => match accounts_text(&app) {
            Ok(v) => json_response(StatusCode::OK, v, None),
            Err(_) => text_response(
                StatusCode::INTERNAL_SERVER_ERROR,
                "не читается список аккаунтов",
            ),
        },
        "/api/log" => {
            let cursor = url::form_urlencoded::parse(query.as_bytes())
                .find(|(k, _)| k == "since")
                .map(|(_, v)| v.into_owned())
                .unwrap_or_else(|| "0".into());
            match cursor.parse::<u64>() {
                Ok(c) => json_response(StatusCode::OK, app.fleet.log_since(c), None),
                Err(_) => text_response(
                    StatusCode::BAD_REQUEST,
                    "курсор лога должен быть целым числом",
                ),
            }
        }
        _ => text_response(StatusCode::NOT_FOUND, "нет такой страницы"),
    }
}

async fn post_route(
    State(app): State<App>,
    AxumPath(path): AxumPath<String>,
    uri: axum::http::Uri,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let path = format!("/{path}");
    if !same_origin(&headers) {
        return api_error(StatusCode::FORBIDDEN, "источник запроса не разрешён");
    }
    if body.len() > 1_048_576 {
        return text_response(StatusCode::PAYLOAD_TOO_LARGE, "запрос слишком большой");
    }
    let value: Value = if body.is_empty() {
        json!({})
    } else {
        match serde_json::from_slice(&body) {
            Ok(v) => v,
            Err(e) => {
                return text_response(
                    StatusCode::BAD_REQUEST,
                    &format!("не разобрал настройки: {e}"),
                );
            }
        }
    };
    if !value.is_object() {
        return text_response(StatusCode::BAD_REQUEST, "ожидался объект JSON");
    }
    if path == "/api/login" {
        let given = value.get("token").and_then(Value::as_str).unwrap_or("");
        if app.token.is_empty() {
            return json_response(
                StatusCode::OK,
                json!({"ok":true,"why":"панель и так открыта"}),
                None,
            );
        }
        if same(&app.token, given) {
            return json_response(
                StatusCode::OK,
                json!({"ok":true,"why":"заходите"}),
                Some(cookie(&app.token)),
            );
        }
        tokio::time::sleep(Duration::from_secs(1)).await;
        return json_response(
            StatusCode::UNAUTHORIZED,
            json!({"ok":false,"why":"ключ не подошёл"}),
            None,
        );
    }
    if path == "/api/logout" {
        return json_response(
            StatusCode::OK,
            json!({"ok":true,"why":"до встречи"}),
            Some("token=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax".into()),
        );
    }
    let query_token = url::form_urlencoded::parse(uri.query().unwrap_or("").as_bytes())
        .find(|(k, _)| k == "token")
        .map(|(_, v)| v.into_owned())
        .unwrap_or_default();
    if !granted(&app, &headers, &query_token) {
        return refuse(&path);
    }
    if !matches!(
        path.as_str(),
        "/api/state" | "/api/accounts" | "/api/config" | "/api/start" | "/api/stop" | "/api/bot"
    ) {
        return text_response(StatusCode::NOT_FOUND, "нет такого запроса");
    }
    let result: crate::Result<Value> = (|| -> crate::Result<Value> {
        match path.as_str() {
            "/api/state" => Ok(state(&app)?),
            "/api/accounts" => {
                if let Some(s) = value.get("text").and_then(Value::as_str) {
                    crate::accounts::save(&crate::accounts::path(&config(&app)), s)?;
                    Ok(
                        json!({"ok":true,"why":format!("аккаунтов в списке: {}",crate::accounts::parse(s).len())}),
                    )
                } else {
                    anyhow::bail!("список аккаунтов должен быть текстом");
                }
            }
            "/api/config" => {
                validate_ui_config(&value)?;
                let mut cfg = config(&app);
                crate::settings::merge(&mut cfg, &value);
                crate::settings::validate(&cfg)?;
                crate::settings::save(&app.path, &cfg)?;
                *app.config.lock().unwrap() = cfg;
                Ok(json!({"ok":true,"why":"настройки сохранены"}))
            }
            "/api/start" => {
                validate_ui_config(&value)?;
                let mut cfg = config(&app);
                crate::settings::merge(&mut cfg, &value);
                crate::settings::validate(&cfg)?;
                crate::settings::save(&app.path, &cfg)?;
                *app.config.lock().unwrap() = cfg.clone();
                match app.fleet.start(&cfg) {
                    Ok(()) => Ok(json!({"ok":true,"why":"выпускаю ботов"})),
                    Err(e) => Ok(json!({"ok":false,"why":e.to_string()})),
                }
            }
            "/api/stop" => {
                let was_running = app.fleet.running();
                app.fleet.stop();
                if was_running {
                    Ok(json!({"ok":true,"why":"останавливаю"}))
                } else {
                    Ok(json!({"ok":false,"why":"боты уже останавливаются или остановлены"}))
                }
            }
            "/api/bot" => {
                let login = value.get("login").and_then(Value::as_str).unwrap_or("");
                let action = value.get("action").and_then(Value::as_str).unwrap_or("");
                if login.is_empty() {
                    Ok(json!({"ok":false,"why":"не сказано, кого"}))
                } else {
                    app.fleet.bot(login, action)?;
                    Ok(json!({"ok":true,"why":"готово"}))
                }
            }
            _ => unreachable!(),
        }
    })();
    match result {
        Ok(v) => json_response(StatusCode::OK, v, None),
        Err(_) => api_error(StatusCode::BAD_REQUEST, "не удалось применить запрос"),
    }
}

fn config(app: &App) -> Value {
    app.config.lock().unwrap().clone()
}
fn state(app: &App) -> crate::Result<Value> {
    let mut v = app.fleet.state();
    let cfg = config(app);
    let text = crate::accounts::read(&crate::accounts::path(&cfg))?;
    let skip = cfg["skip"].as_array().cloned().unwrap_or_default();
    let available: Vec<_> = crate::accounts::parse(&text)
        .into_iter()
        .filter(|(login, _)| !skip.iter().any(|v| v.as_str() == Some(login)))
        .collect();
    let mut public_cfg = cfg.clone();
    if let Some(web) = public_cfg.get_mut("web").and_then(Value::as_object_mut) {
        web.remove("token");
    }
    v["config"] = public_cfg;
    v["kinds"] = crate::settings::kinds();
    v["accounts"] = json!(available.len());
    let rejected = v["rejected"].as_array().cloned().unwrap_or_default();
    let rejected: Vec<_> = rejected
        .into_iter()
        .filter(|login| {
            available
                .iter()
                .any(|(name, _)| login.as_str() == Some(name))
        })
        .collect();
    v["rejected"] = json!(rejected);
    v["guarded"] = json!(!app.token.is_empty());
    v["human"] = crate::settings::human();
    Ok(v)
}
fn accounts_text(app: &App) -> crate::Result<Value> {
    let t = crate::accounts::read(&crate::accounts::path(&config(app)))?;
    Ok(json!({"text":t,"count":crate::accounts::parse(&t).len()}))
}
fn same(a: &str, b: &str) -> bool {
    use subtle::ConstantTimeEq;
    !b.is_empty() && a.as_bytes().ct_eq(b.as_bytes()).into()
}
fn validate_ui_config(patch: &Value) -> crate::Result<()> {
    let allowed = ["squads", "humanize", "autostart", "minutes", "start_pause"];
    let object = patch
        .as_object()
        .ok_or_else(|| anyhow::anyhow!("ожидался объект настроек"))?;
    if object.keys().any(|key| !allowed.contains(&key.as_str())) {
        anyhow::bail!("в запросе есть неизвестные настройки");
    }
    Ok(())
}
fn same_origin(h: &HeaderMap) -> bool {
    if h.get("sec-fetch-site")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v == "cross-site")
    {
        return false;
    }
    let Some(origin) = h.get(header::ORIGIN).and_then(|v| v.to_str().ok()) else {
        return true;
    };
    let Some(host) = h.get(header::HOST).and_then(|v| v.to_str().ok()) else {
        return false;
    };
    url::Url::parse(origin).ok().is_some_and(|u| {
        let Some(name) = u.host_str() else {
            return false;
        };
        let authority = match u.port() {
            Some(port) => format!("{name}:{port}"),
            None => name.to_owned(),
        };
        authority.eq_ignore_ascii_case(host)
    })
}
fn granted(app: &App, h: &HeaderMap, q: &str) -> bool {
    app.token.is_empty()
        || same(&app.token, q)
        || h.get(header::COOKIE)
            .and_then(|x| x.to_str().ok())
            .unwrap_or("")
            .split(';')
            .any(|p| {
                p.trim().strip_prefix("token=").is_some_and(|v| {
                    same(
                        &app.token,
                        &url::form_urlencoded::parse(format!("v={v}").as_bytes())
                            .next()
                            .unwrap()
                            .1,
                    )
                })
            })
}
fn cookie(t: &str) -> String {
    format!(
        "token={}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax",
        url::form_urlencoded::byte_serialize(t.as_bytes()).collect::<String>()
    )
}
fn refuse(path: &str) -> Response {
    if path.starts_with("/api/") {
        json_response(
            StatusCode::UNAUTHORIZED,
            json!({"ok":false,"why":"нужен ключ","login":true}),
            None,
        )
    } else {
        redirect("/login", None)
    }
}
fn redirect(to: &str, c: Option<String>) -> Response {
    let mut r = StatusCode::FOUND.into_response();
    r.headers_mut()
        .insert(header::LOCATION, HeaderValue::from_str(to).unwrap());
    headers(&mut r, c);
    r
}
fn json_response(code: StatusCode, v: Value, c: Option<String>) -> Response {
    let mut r = (
        code,
        [(header::CONTENT_TYPE, "application/json; charset=utf-8")],
        v.to_string(),
    )
        .into_response();
    headers(&mut r, c);
    r
}
fn api_error(code: StatusCode, why: &str) -> Response {
    json_response(code, json!({"ok":false,"why":why}), None)
}
fn text_response(code: StatusCode, s: &str) -> Response {
    let mut r = (
        code,
        [(header::CONTENT_TYPE, "text/plain; charset=utf-8")],
        s.to_owned(),
    )
        .into_response();
    headers(&mut r, None);
    r
}
fn headers(r: &mut Response, c: Option<String>) {
    r.headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    r.headers_mut().insert(
        "x-robots-tag",
        HeaderValue::from_static("noindex, nofollow, noarchive"),
    );
    r.headers_mut()
        .insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    if let Some(c) = c
        && let Ok(v) = HeaderValue::from_str(&c)
    {
        r.headers_mut().insert(header::SET_COOKIE, v);
    }
}
fn asset(p: &str) -> Option<(&'static [u8], &'static str)> {
    let x = match p {
        "/login" | "/login.html" => (
            include_bytes!("../magic_bots/web/static/login.html").as_slice(),
            "text/html; charset=utf-8",
        ),
        "/ui.js" => (
            include_bytes!("../magic_bots/web/static/ui.js").as_slice(),
            "text/javascript; charset=utf-8",
        ),
        "/app.js" => (
            include_bytes!("../magic_bots/web/static/app.js").as_slice(),
            "text/javascript; charset=utf-8",
        ),
        "/ui.css" => (
            include_bytes!("../magic_bots/web/static/ui.css").as_slice(),
            "text/css; charset=utf-8",
        ),
        "/icon.svg" => (
            include_bytes!("../magic_bots/web/static/icon.svg").as_slice(),
            "image/svg+xml",
        ),
        "/robots.txt" => (
            include_bytes!("../magic_bots/web/static/robots.txt").as_slice(),
            "text/plain; charset=utf-8",
        ),
        "/index.html" => (
            include_bytes!("../magic_bots/web/static/index.html").as_slice(),
            "text/html; charset=utf-8",
        ),
        "/fonts/inter-latin.woff2" => (
            include_bytes!("../magic_bots/web/static/fonts/inter-latin.woff2").as_slice(),
            "font/woff2",
        ),
        "/fonts/inter-cyrillic.woff2" => (
            include_bytes!("../magic_bots/web/static/fonts/inter-cyrillic.woff2").as_slice(),
            "font/woff2",
        ),
        _ => return None,
    };
    Some(x)
}
fn asset_response(a: (&'static [u8], &'static str)) -> Response {
    let mut r = (StatusCode::OK, [(header::CONTENT_TYPE, a.1)], a.0).into_response();
    headers(&mut r, None);
    r
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{body::Body, http::Request};
    use tower::ServiceExt;

    fn app(token: &str) -> Router {
        let dir = tempfile::tempdir().unwrap();
        let cfg_path = dir.path().join("config.json");
        let accounts_path = dir.path().join("accounts.txt");
        std::fs::write(&accounts_path, "").unwrap();
        let cfg = json!({"accounts":accounts_path,"web":{"token":token}});
        // Keep the temp directory alive for the lifetime of the request via the accounts path.
        std::mem::forget(dir);
        router(crate::fleet::Fleet::new(), cfg, cfg_path)
    }

    #[tokio::test]
    async fn protected_dashboard_and_api_need_cookie() {
        let app = app("secret");
        let page = app
            .clone()
            .oneshot(Request::builder().uri("/").body(Body::empty()).unwrap())
            .await
            .unwrap();
        assert_eq!(page.status(), StatusCode::FOUND);
        assert_eq!(page.headers()[header::LOCATION], "/login");
        let api = app
            .oneshot(
                Request::builder()
                    .uri("/api/state")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(api.status(), StatusCode::UNAUTHORIZED);
    }

    #[tokio::test]
    async fn token_link_sets_cookie_and_redirects_without_token_in_url() {
        let response = app("secret")
            .oneshot(
                Request::builder()
                    .uri("/?token=secret")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::FOUND);
        assert_eq!(response.headers()[header::LOCATION], "/");
        assert!(
            response.headers()[header::SET_COOKIE]
                .to_str()
                .unwrap()
                .contains("HttpOnly")
        );
    }

    #[tokio::test]
    async fn authorized_state_hides_token_and_log_keeps_next_cursor() {
        let app = app("secret");
        let state_response = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri("/api/state")
                    .header(header::COOKIE, "token=secret")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(state_response.status(), StatusCode::OK);
        let state_body = axum::body::to_bytes(state_response.into_body(), 1_000_000)
            .await
            .unwrap();
        let state: Value = serde_json::from_slice(&state_body).unwrap();
        assert!(state["config"]["web"].get("token").is_none());
        assert_eq!(state["guarded"], true);

        let log_response = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri("/api/log?since=0")
                    .header(header::COOKIE, "token=secret")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        let log_body = axum::body::to_bytes(log_response.into_body(), 1_000_000)
            .await
            .unwrap();
        let log: Value = serde_json::from_slice(&log_body).unwrap();
        assert!(log.get("next").is_some());
        assert!(log.get("cursor").is_none());

        let ui = app
            .oneshot(
                Request::builder()
                    .uri("/ui.js")
                    .header(header::COOKIE, "token=secret")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(ui.status(), StatusCode::OK);
        assert_eq!(
            ui.headers()[header::CONTENT_TYPE],
            "text/javascript; charset=utf-8"
        );
    }

    #[tokio::test]
    async fn rejects_cross_origin_posts_and_config_path_changes() {
        let app = app("secret");
        let origin = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/config")
                    .header(header::COOKIE, "token=secret")
                    .header(header::ORIGIN, "https://attacker.invalid")
                    .header(header::HOST, "localhost:8080")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"accounts":"/etc/passwd"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(origin.status(), StatusCode::FORBIDDEN);
        let invalid = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/config")
                    .header(header::COOKIE, "token=secret")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"accounts":"/etc/passwd"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(invalid.status(), StatusCode::BAD_REQUEST);
    }
}
