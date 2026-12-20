use anyhow::{Context, Result, ensure};
use clap::Parser;
use magic_bots::{accounts, fleet::Fleet, settings, tools, web};
use std::{
    io::IsTerminal,
    net::{IpAddr, Ipv4Addr, SocketAddr},
    path::PathBuf,
};
use tokio::runtime::Builder;

#[derive(Parser)]
#[command(version, about = "Magic Bots · управление игровыми ботами")]
struct Args {
    #[arg(long, default_value = "config.json")]
    config: PathBuf,
    /// Только локальная веб-панель, без окна Tauri.
    #[arg(long, conflicts_with = "no_web")]
    web: bool,
    /// Запустить ботов без панели и окна.
    #[arg(long, conflicts_with = "stopped")]
    no_web: bool,
    /// Не запускать ботов при открытии панели.
    #[arg(long)]
    stopped: bool,
    #[arg(long)]
    host: Option<IpAddr>,
    #[arg(long)]
    port: Option<u16>,
    /// Временный ключ панели вместо сохранённого.
    #[arg(long)]
    token: Option<String>,
    #[arg(long)]
    minutes: Option<u32>,
    /// register, chars, spellbook, probe, scout, protocol, atlas
    #[arg(trailing_var_arg = true, allow_hyphen_values = true)]
    tool: Vec<String>,
}

fn main() -> Result<()> {
    let args = Args::parse();
    if !args.tool.is_empty() {
        let config = if args.config.exists() {
            settings::load(&args.config)?
        } else {
            settings::defaults()
        };
        return match tools::run(&args.tool, &config) {
            Err(e)
                if e.downcast_ref::<clap::Error>()
                    .is_some_and(|err| err.kind() == clap::error::ErrorKind::DisplayHelp) =>
            {
                print!("{e}");
                Ok(())
            }
            result => result,
        };
    }
    let mut config = settings::load(&args.config)?;
    let records = accounts::read(&accounts::path(&config))?;
    if let Some(minutes) = args.minutes {
        config["minutes"] = minutes.into();
    }
    settings::validate(&config)?;
    let fleet = Fleet::new();
    if args.no_web {
        let handle = fleet.clone();
        ctrlc::set_handler(move || handle.stop())?;
        fleet.start(&config)?;
        fleet.wait();
        return Ok(());
    }

    let desktop = cfg!(feature = "desktop") && !args.web;
    let host = args.host.unwrap_or(Ipv4Addr::LOCALHOST.into());
    ensure!(
        host.is_loopback(),
        "панель доступна только на локальном адресе"
    );
    let port = args.port.unwrap_or_else(|| {
        if desktop {
            0
        } else {
            magic_bots::num(&config["web"]["port"]) as u16
        }
    });
    let runtime = Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()?;
    let listener = runtime
        .block_on(tokio::net::TcpListener::bind(SocketAddr::new(host, port)))
        .context("не удалось открыть порт панели")?;
    let addr = listener.local_addr()?;
    let token = args
        .token
        .as_deref()
        .or_else(|| config["web"]["token"].as_str())
        .context("не задан ключ панели")?;
    ensure!(!token.is_empty(), "пустой ключ панели");
    let mut url = url::Url::parse(&format!("http://{addr}/"))?;
    url.query_pairs_mut().append_pair("token", token);
    let autostart =
        !args.stopped && config["autostart"] == true && !accounts::parse(&records).is_empty();
    if autostart {
        fleet.start(&config)?;
    }
    let router = web::router_with_token(fleet.clone(), config, args.config, args.token);
    let server = runtime.spawn(async move { axum::serve(listener, router).await });
    let result = if desktop {
        desktop_window(url)
    } else {
        if std::io::stdout().is_terminal() {
            println!("Панель: {url}");
        } else {
            println!("Панель: http://{addr}/login");
        }
        runtime.block_on(async move {
            tokio::select! {
                result = server => result?.map_err(Into::into),
                result = tokio::signal::ctrl_c() => result.map_err(Into::into)
            }
        })
    };
    fleet.stop();
    result
}

#[cfg(feature = "desktop")]
fn desktop_window(url: url::Url) -> Result<()> {
    tauri::Builder::default()
        .setup(move |app| {
            let origin = url.origin();
            tauri::WebviewWindowBuilder::new(app, "main", tauri::WebviewUrl::External(url))
                .title("Magic Bots")
                .inner_size(1180.0, 760.0)
                .min_inner_size(720.0, 480.0)
                .incognito(true)
                .on_navigation(move |dest| dest.origin() == origin)
                .build()?;
            Ok(())
        })
        .run(tauri::generate_context!())?;
    Ok(())
}

#[cfg(not(feature = "desktop"))]
fn desktop_window(_: url::Url) -> Result<()> {
    unreachable!("desktop support disabled")
}
