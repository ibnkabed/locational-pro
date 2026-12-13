//! dlcore: signs an iOS app with a free Apple Account and installs it on a connected iPhone.
//!
//! The engine shared by Downloadal and Locational Pro. It talks JSON lines: every event goes to stdout as one
//! JSON object per line, and every answer it needs (the password, a two-factor code) comes from stdin as one
//! JSON object per line. Logs go to stderr. The password goes to Apple only; with `--remember` it is kept in
//! Windows Credential Manager so the app can be renewed before its 7 days end.
//!
//!   dlcore devices
//!   dlcore install --udid <udid> --ipa <file.ipa> --apple-id <email> --service <name> [--remember] [--saved]
//!   dlcore wifi --udid <udid>
//!   dlcore forget --apple-id <email> --service <name>

use std::{path::PathBuf, sync::Arc};

use idevice::{
    IdeviceService,
    lockdown::LockdownClient,
    provider::IdeviceProvider,
    usbmuxd::{Connection, UsbmuxdAddr, UsbmuxdConnection, UsbmuxdDevice},
};
use isideload::{
    anisette::remote_v3::RemoteV3AnisetteProvider,
    auth::apple_account::{AppleAccount, TwoFactorCallbackParams, TwoFactorCallbackResponse},
    dev::{developer_session::DeveloperSession, devices::DevicesApi},
    sideload::{SideloaderBuilder, TeamSelection, builder::MaxCertsBehavior},
    util::{
        callbacks::{ExtensionsBehaviorCallbackBox, MaxCertsCallbackBox},
        keyring_storage::KeyringStorage,
    },
};
use serde_json::{Value, json};
use tokio::{
    io::{AsyncBufReadExt, BufReader, Lines, Stdin},
    sync::Mutex,
};

type Input = Arc<Mutex<Lines<BufReader<Stdin>>>>;

const LABEL: &str = "dlcore";

fn emit(value: Value) {
    println!("{}", value);
}

fn fail(message: impl std::fmt::Display) -> ! {
    emit(json!({"event": "error", "message": message.to_string()}));
    std::process::exit(1);
}

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

fn flag(args: &[String], name: &str) -> bool {
    args.iter().any(|a| a == name)
}

fn need(args: &[String], name: &str) -> String {
    arg(args, name).unwrap_or_else(|| fail(format!("missing {name}")))
}

async fn read_answer(input: &Input) -> Value {
    let mut lines = input.lock().await;
    match lines.next_line().await {
        Ok(Some(line)) => serde_json::from_str(&line).unwrap_or(Value::Null),
        _ => Value::Null,
    }
}

fn password_entry(service: &str, apple_id: &str) -> keyring::Entry {
    keyring::Entry::new(&format!("{service}.account"), apple_id).unwrap_or_else(|e| fail(e))
}

async fn usb_devices() -> Vec<UsbmuxdDevice> {
    let mut mux = UsbmuxdConnection::default()
        .await
        .unwrap_or_else(|e| fail(format!("usbmuxd: {e:?}. Install Apple Devices (or iTunes) from Microsoft Store.")));
    mux.get_devices().await.unwrap_or_else(|e| fail(format!("usbmuxd: {e:?}")))
}

fn connection_name(dev: &UsbmuxdDevice) -> &'static str {
    match dev.connection_type {
        Connection::Usb => "usb",
        Connection::Network(_) => "wifi",
        _ => "other",
    }
}

async fn lockdown_value(provider: &impl IdeviceProvider, key: &str) -> Option<String> {
    let mut lockdown = LockdownClient::connect(provider).await.ok()?;
    let pairing = provider.get_pairing_file().await.ok()?;
    lockdown.start_session(&pairing).await.ok()?;
    lockdown.get_value(Some(key), None).await.ok()?.as_string().map(str::to_string)
}

/// The device to use: by udid, preferring the cable over Wi-Fi.
async fn find_device(udid: &str) -> UsbmuxdDevice {
    let mut found: Vec<UsbmuxdDevice> = usb_devices().await.into_iter().filter(|d| d.udid == udid).collect();
    found.sort_by_key(|d| if matches!(d.connection_type, Connection::Usb) { 0 } else { 1 });
    found.into_iter().next().unwrap_or_else(|| fail("the iPhone is not connected"))
}

async fn cmd_devices() {
    let addr = UsbmuxdAddr::from_env_var().unwrap_or_default();
    let mut list = Vec::new();
    for dev in usb_devices().await {
        let provider = dev.to_provider(addr.clone(), LABEL);
        list.push(json!({
            "udid": dev.udid,
            "connection": connection_name(&dev),
            "name": lockdown_value(&provider, "DeviceName").await,
            "ios": lockdown_value(&provider, "ProductVersion").await,
        }));
    }
    emit(json!({"event": "devices", "devices": list}));
}

async fn cmd_wifi(args: &[String]) {
    let udid = need(args, "--udid");
    let dev = find_device(&udid).await;
    let provider = dev.to_provider(UsbmuxdAddr::from_env_var().unwrap_or_default(), LABEL);
    let mut lockdown = LockdownClient::connect(&provider).await.unwrap_or_else(|e| fail(format!("{e:?}")));
    let pairing = provider.get_pairing_file().await.unwrap_or_else(|e| fail(format!("{e:?}")));
    lockdown.start_session(&pairing).await.unwrap_or_else(|e| fail(format!("{e:?}")));
    lockdown
        .set_value("EnableWifiConnections", plist::Value::Boolean(true), Some("com.apple.mobile.wireless_lockdown"))
        .await
        .unwrap_or_else(|e| fail(format!("{e:?}")));
    emit(json!({"event": "done", "wifi": true}));
}

fn cmd_forget(args: &[String]) {
    let entry = password_entry(&need(args, "--service"), &need(args, "--apple-id"));
    let _ = entry.delete_credential();
    emit(json!({"event": "done", "forgotten": true}));
}

fn bundle_id_of(app_dir: &PathBuf) -> Option<String> {
    let info = plist::Value::from_file(app_dir.join("Info.plist")).ok()?;
    info.as_dictionary()?.get("CFBundleIdentifier")?.as_string().map(str::to_string)
}

async fn cmd_install(args: &[String], input: Input) {
    let udid = need(args, "--udid");
    let ipa = PathBuf::from(need(args, "--ipa"));
    let apple_id = need(args, "--apple-id");
    let service = need(args, "--service");
    let saved = flag(args, "--saved");
    if !ipa.is_file() {
        fail("the app file is missing");
    }

    let password = if saved {
        password_entry(&service, &apple_id)
            .get_password()
            .unwrap_or_else(|_| fail("no saved sign-in: sign in again"))
    } else {
        emit(json!({"event": "password"}));
        read_answer(&input).await["password"].as_str().map(str::to_string).unwrap_or_else(|| fail("no password"))
    };

    emit(json!({"event": "status", "step": "signing-in"}));
    let two_factor_input = input.clone();
    let two_factor = move |params: TwoFactorCallbackParams| {
        let input = two_factor_input.clone();
        async move {
            if saved {
                emit(json!({"event": "needs-sign-in"}));
                return Ok(TwoFactorCallbackResponse::Abort);
            }
            let numbers: Vec<Value> = params
                .numbers
                .iter()
                .map(|n| json!({"id": n.id, "number": n.number_with_dial_code}))
                .collect();
            emit(json!({"event": "2fa", "sms": params.sms, "unknown": params.unknown,
                        "error": params.last_error, "numbers": numbers, "selected": params.selected_number_id}));
            let answer = read_answer(&input).await;
            Ok(if let Some(code) = answer["code"].as_str() {
                TwoFactorCallbackResponse::SubmitCode(code.trim().to_string())
            } else if let Some(id) = answer["sms"].as_u64() {
                TwoFactorCallbackResponse::SendSms(id as u32)
            } else if answer["devices"].as_bool() == Some(true) {
                TwoFactorCallbackResponse::SendToDevices
            } else if answer["resend"].as_bool() == Some(true) {
                TwoFactorCallbackResponse::ResendCode
            } else {
                TwoFactorCallbackResponse::Abort
            })
        }
    };

    let storage_service = format!("{service}.signing");
    let anisette = RemoteV3AnisetteProvider::default_provider()
        .unwrap_or_else(|e| fail(e))
        .set_storage(Box::new(KeyringStorage::new(storage_service.clone())))
        .set_serial_number("2".to_string());
    let mut account: AppleAccount = AppleAccount::builder(&apple_id)
        .anisette_provider(anisette)
        .login(&password, two_factor)
        .await
        .unwrap_or_else(|e| fail(format!("Apple Account sign-in failed: {e}")));
    if flag(args, "--remember") && !saved {
        let _ = password_entry(&service, &apple_id).set_password(&password);
    }
    let dev_session = DeveloperSession::from_account(&mut account)
        .await
        .unwrap_or_else(|e| fail(format!("Apple developer session failed: {e}")));

    emit(json!({"event": "status", "step": "preparing"}));
    let dev = find_device(&udid).await;
    let provider = dev.to_provider(UsbmuxdAddr::from_env_var().unwrap_or_default(), LABEL);
    let name = lockdown_value(&provider, "DeviceName").await.unwrap_or_else(|| "iPhone".to_string());

    let mut sideloader = SideloaderBuilder::<MaxCertsCallbackBox, ExtensionsBehaviorCallbackBox>::new(dev_session, apple_id.clone())
        .team_selection(TeamSelection::First)
        .max_certs_behavior(MaxCertsBehavior::Revoke)
        .storage(Box::new(KeyringStorage::new(storage_service)))
        .machine_name(service.clone())
        .build();

    let team = sideloader.get_team().await.unwrap_or_else(|e| fail(format!("no developer team: {e}")));
    sideloader
        .get_dev_session()
        .ensure_device_registered(&team, &name, &udid, None)
        .await
        .unwrap_or_else(|e| fail(format!("could not register the iPhone: {e}")));

    emit(json!({"event": "status", "step": "signing"}));
    let progress = async |p: f32| emit(json!({"event": "progress", "value": p}));
    let (signed, _) = sideloader
        .sign_app(ipa, Some(team.clone()), false, Some(progress), None, Some(&udid))
        .await
        .unwrap_or_else(|e| fail(format!("signing failed: {e}")));
    let bundle_id = bundle_id_of(&signed);

    emit(json!({"event": "status", "step": "installing"}));
    isideload::sideload::install::install_app(&provider, &signed, |p| {
        emit(json!({"event": "progress", "value": 0.3 + 0.7 * (p as f32) / 100.0}));
    })
    .await
    .unwrap_or_else(|e| fail(format!("install failed: {e}")));
    let _ = std::fs::remove_dir_all(&signed);

    emit(json!({"event": "done", "bundle_id": bundle_id, "team": team.team_id, "valid_days": 7}));
}

#[tokio::main]
async fn main() {
    rustls::crypto::ring::default_provider().install_default().ok();
    isideload::init().ok();
    tracing_subscriber::fmt().with_writer(std::io::stderr).with_max_level(tracing::Level::INFO).init();

    let args: Vec<String> = std::env::args().collect();
    let input: Input = Arc::new(Mutex::new(BufReader::new(tokio::io::stdin()).lines()));
    match args.get(1).map(String::as_str) {
        Some("devices") => cmd_devices().await,
        Some("install") => cmd_install(&args, input).await,
        Some("wifi") => cmd_wifi(&args).await,
        Some("forget") => cmd_forget(&args),
        Some("version") => emit(json!({"event": "version", "version": env!("CARGO_PKG_VERSION")})),
        _ => fail("usage: dlcore devices | install | wifi | forget | version"),
    }
}
