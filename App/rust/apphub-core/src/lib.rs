//! 源集 YuanJi 核心逻辑：站点 API、本地缓存、收藏/历史、搜索排序、下载。
//! 界面层是原生 SwiftUI，本 crate 经 UniFFI 暴露接口。

use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

uniffi::setup_scaffolding!();

pub const BASE_URL: &str = "https://ipa.vrrc.ccwu.cc";
const USER_AGENT: &str = "YuanJi/2.1 (iOS)";

// ---------- 模型（字段与站点 API 一一对应） ----------

#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct AppItem {
    pub id: i64,
    pub name: String,
    pub bundle_id: String,
    pub version: String,
    pub build: String,
    pub min_os: String,
    pub size: i64,
    pub category: String,
    pub cached: bool,
    pub downloads: i64,
    pub filename: String,
    pub description: String,
    pub source: String,
    pub icon_url: String,
    pub download_url: String,
    pub detail_url: String,
    pub category_source_url: String,
    pub updated_at: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct Category {
    pub name: String,
    pub slug: String,
    pub icon: String,
    pub count: i64,
    pub source_url: String,
    pub page_url: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct NewsItem {
    pub tag: String,
    pub date: String,
    pub source: String,
    pub title: String,
    pub points: Vec<String>,
    pub url: String,
    pub link: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct Stats {
    pub apps: i64,
    pub downloads: i64,
    pub cached: i64,
    pub categories: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct Favorite {
    pub bundle_id: String,
    pub app_id: i64,
    pub name: String,
    pub version: String,
    pub icon_url: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct DownloadRecord {
    pub app_id: i64,
    pub name: String,
    pub version: String,
    pub filename: String,
    pub size: i64,
    pub ts: i64,
}

#[derive(Debug, Clone, uniffi::Record)]
pub struct UpdateInfo {
    pub bundle_id: String,
    pub name: String,
    pub old_version: String,
    pub new_version: String,
    pub app_id: i64,
}

#[derive(Debug, Clone, uniffi::Record)]
pub struct SourceInfo {
    pub name: String,
    pub url: String,
    pub count: i64,
}

/// 工单回复。ts 兼容接口返回的数字时间戳或字符串，统一存字符串。
#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct TicketReply {
    #[serde(default)]
    pub author: String,
    #[serde(default)]
    pub body: String,
    #[serde(default, deserialize_with = "flex_string")]
    pub ts: String,
}

/// 工单详情（GET /api/tickets/<code>）。
#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct Ticket {
    #[serde(default)]
    pub code: String,
    #[serde(default, rename = "type")]
    pub ticket_type: String,
    #[serde(default)]
    pub title: String,
    #[serde(default, deserialize_with = "flex_string")]
    pub contact: String,
    #[serde(default)]
    pub status: String,
    #[serde(default, deserialize_with = "flex_string")]
    pub created_at: String,
    #[serde(default, deserialize_with = "flex_string")]
    pub updated_at: String,
    #[serde(default)]
    pub replies: Vec<TicketReply>,
}

/// App 最新版信息（GET /api/app-version）。build 兼容数字或字符串。
#[derive(Debug, Clone, Serialize, Deserialize, uniffi::Record)]
pub struct AppVersionInfo {
    #[serde(default)]
    pub version: String,
    #[serde(default, deserialize_with = "flex_string")]
    pub build: String,
    #[serde(default)]
    pub url: String,
    #[serde(default, deserialize_with = "flex_string")]
    pub notes: String,
}

/// 接口字段类型不完全统一（数字/字符串/null 都可能出现），统一收成字符串。
fn flex_string<'de, D>(d: D) -> Result<String, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let v = Option::<serde_json::Value>::deserialize(d)?;
    Ok(match v {
        None | Some(serde_json::Value::Null) => String::new(),
        Some(serde_json::Value::String(s)) => s,
        Some(other) => other.to_string(),
    })
}

#[derive(Debug, thiserror::Error, uniffi::Error)]
pub enum CoreError {
    #[error("Network request failed: {msg}")]
    Network { msg: String },
    #[error("Data parsing failed: {msg}")]
    Parse { msg: String },
    #[error("Local storage failed: {msg}")]
    Storage { msg: String },
}

fn net<E: std::fmt::Display>(e: E) -> CoreError {
    CoreError::Network { msg: e.to_string() }
}

// ---------- API 响应包装 ----------

#[derive(Deserialize)]
struct AppsResp {
    total: i64,
    apps: Vec<AppItem>,
}
#[derive(Deserialize)]
struct CatsResp {
    categories: Vec<Category>,
}
#[derive(Deserialize)]
struct NewsResp {
    news: Vec<NewsItem>,
}
#[derive(Deserialize)]
struct SubmitTicketResp {
    #[serde(default)]
    ok: bool,
    #[serde(default, deserialize_with = "flex_string")]
    code: String,
    #[serde(default, deserialize_with = "flex_string")]
    error: String,
}
#[derive(Deserialize)]
struct OkResp {
    #[serde(default)]
    ok: bool,
    #[serde(default, deserialize_with = "flex_string")]
    error: String,
}

// ---------- 本地持久化 ----------

#[derive(Default, Serialize, Deserialize)]
struct Cache {
    apps: Vec<AppItem>,
    categories: Vec<Category>,
    news: Vec<NewsItem>,
    stats: Option<Stats>,
}

#[derive(Default, Serialize, Deserialize)]
struct UserState {
    #[serde(default)]
    favorites: Vec<Favorite>,
    #[serde(default)]
    recent: Vec<i64>,
    #[serde(default)]
    downloads: Vec<DownloadRecord>,
    /// 本机提交/添加过的工单号（2.1.0 新增，旧 state.json 无此字段靠 default 兼容）
    #[serde(default)]
    ticket_codes: Vec<String>,
}

fn now_ts() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

/// 版本号比较：按数字段逐段比，非数字段按字符串比。返回 -1/0/1。
pub fn version_cmp(a: &str, b: &str) -> i32 {
    let pa: Vec<&str> = a.split(|c: char| !c.is_ascii_alphanumeric()).filter(|s| !s.is_empty()).collect();
    let pb: Vec<&str> = b.split(|c: char| !c.is_ascii_alphanumeric()).filter(|s| !s.is_empty()).collect();
    for i in 0..pa.len().max(pb.len()) {
        let x = pa.get(i).copied().unwrap_or("0");
        let y = pb.get(i).copied().unwrap_or("0");
        let ord = match (x.parse::<u64>(), y.parse::<u64>()) {
            (Ok(nx), Ok(ny)) => nx.cmp(&ny),
            _ => x.cmp(y),
        };
        if ord != std::cmp::Ordering::Equal {
            return if ord == std::cmp::Ordering::Less { -1 } else { 1 };
        }
    }
    0
}

/// 本地搜索过滤 + 排序（离线时用，也供测试）。
pub fn filter_apps(apps: &[AppItem], query: &str, category: &str, sort: &str) -> Vec<AppItem> {
    let q = query.trim().to_lowercase();
    let mut out: Vec<AppItem> = apps
        .iter()
        .filter(|a| category.is_empty() || a.category == category)
        .filter(|a| {
            q.is_empty()
                || a.name.to_lowercase().contains(&q)
                || a.bundle_id.to_lowercase().contains(&q)
                || a.filename.to_lowercase().contains(&q)
                || a.description.to_lowercase().contains(&q)
        })
        .cloned()
        .collect();
    match sort {
        "downloads" => out.sort_by(|a, b| b.downloads.cmp(&a.downloads)),
        "name" => out.sort_by(|a, b| a.name.to_lowercase().cmp(&b.name.to_lowercase())),
        "size" => out.sort_by(|a, b| b.size.cmp(&a.size)),
        _ => out.sort_by(|a, b| b.updated_at.cmp(&a.updated_at)),
    }
    out
}

#[uniffi::export(callback_interface)]
pub trait DownloadProgress: Send + Sync {
    fn on_progress(&self, downloaded: u64, total: u64);
}

#[derive(uniffi::Object)]
pub struct Core {
    dir: PathBuf,
    cache: Mutex<Cache>,
    state: Mutex<UserState>,
}

impl Core {
    fn load<T: for<'de> Deserialize<'de> + Default>(&self, file: &str) -> T {
        std::fs::read_to_string(self.dir.join(file))
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default()
    }
    fn save<T: Serialize>(&self, file: &str, v: &T) {
        if let Ok(s) = serde_json::to_string(v) {
            let tmp = self.dir.join(format!("{file}.tmp"));
            if std::fs::write(&tmp, s).is_ok() {
                let _ = std::fs::rename(&tmp, self.dir.join(file));
            }
        }
    }
    fn get_json<T: for<'de> Deserialize<'de>>(&self, path: &str) -> Result<T, CoreError> {
        let url = format!("{BASE_URL}{path}");
        let resp = ureq::get(&url)
            .timeout(std::time::Duration::from_secs(20))
            .set("User-Agent", USER_AGENT)
            .call()
            .map_err(net)?;
        resp.into_json::<T>()
            .map_err(|e| CoreError::Parse { msg: e.to_string() })
    }
    fn post_json<T: for<'de> Deserialize<'de>>(
        &self,
        path: &str,
        body: serde_json::Value,
    ) -> Result<T, CoreError> {
        let url = format!("{BASE_URL}{path}");
        match ureq::post(&url)
            .timeout(std::time::Duration::from_secs(20))
            .set("User-Agent", USER_AGENT)
            .send_json(body)
        {
            Ok(resp) => resp
                .into_json::<T>()
                .map_err(|e| CoreError::Parse { msg: e.to_string() }),
            Err(ureq::Error::Status(code, resp)) => {
                let text = resp.into_string().unwrap_or_default();
                let detail = serde_json::from_str::<OkResp>(&text)
                    .map(|r| r.error)
                    .unwrap_or_default();
                Err(CoreError::Network {
                    msg: if detail.is_empty() {
                        format!("HTTP {code}")
                    } else {
                        detail
                    },
                })
            }
            Err(e) => Err(net(e)),
        }
    }
}

/// 工单号进 URL 路径前做百分号编码（只保留 unreserved 字符）。
fn path_escape(s: &str) -> String {
    let mut out = String::new();
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(b as char)
            }
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

#[uniffi::export]
impl Core {
    #[uniffi::constructor]
    pub fn new(data_dir: String) -> std::sync::Arc<Self> {
        let dir = PathBuf::from(data_dir);
        let _ = std::fs::create_dir_all(&dir);
        let core = Core {
            dir,
            cache: Mutex::new(Cache::default()),
            state: Mutex::new(UserState::default()),
        };
        *core.cache.lock().unwrap() = core.load("cache.json");
        *core.state.lock().unwrap() = core.load("state.json");
        std::sync::Arc::new(core)
    }

    /// 拉取全部应用（分页合并）并写缓存；失败时返回缓存（离线可用）。
    pub fn refresh_apps(&self) -> Result<Vec<AppItem>, CoreError> {
        let mut all: Vec<AppItem> = Vec::new();
        let mut page = 1;
        loop {
            let resp: AppsResp = match self.get_json(&format!(
                "/api/apps?per_page=100&sort=new&page={page}"
            )) {
                Ok(r) => r,
                Err(e) => {
                    let cached = self.cache.lock().unwrap().apps.clone();
                    if !cached.is_empty() {
                        return Ok(cached);
                    }
                    return Err(e);
                }
            };
            let total = resp.total;
            all.extend(resp.apps);
            if (all.len() as i64) >= total || total == 0 {
                break;
            }
            page += 1;
            if page > 20 {
                break;
            }
        }
        let mut cache = self.cache.lock().unwrap();
        cache.apps = all.clone();
        self.save("cache.json", &*cache);
        Ok(all)
    }

    pub fn cached_apps(&self) -> Vec<AppItem> {
        self.cache.lock().unwrap().apps.clone()
    }

    pub fn search(&self, query: String, category: String, sort: String) -> Vec<AppItem> {
        filter_apps(&self.cache.lock().unwrap().apps, &query, &category, &sort)
    }

    pub fn refresh_categories(&self) -> Result<Vec<Category>, CoreError> {
        match self.get_json::<CatsResp>("/api/categories") {
            Ok(r) => {
                let mut cache = self.cache.lock().unwrap();
                cache.categories = r.categories.clone();
                self.save("cache.json", &*cache);
                Ok(r.categories)
            }
            Err(e) => {
                let c = self.cache.lock().unwrap().categories.clone();
                if c.is_empty() { Err(e) } else { Ok(c) }
            }
        }
    }

    pub fn refresh_news(&self, lang: String) -> Result<Vec<NewsItem>, CoreError> {
        let lang = match lang.as_str() { "en" | "hant" => lang.as_str(), _ => "zh" };
        match self.get_json::<NewsResp>(&format!("/api/news?lang={lang}")) {
            Ok(r) => {
                let mut cache = self.cache.lock().unwrap();
                cache.news = r.news.clone();
                self.save("cache.json", &*cache);
                Ok(r.news)
            }
            Err(e) => {
                let n = self.cache.lock().unwrap().news.clone();
                if n.is_empty() { Err(e) } else { Ok(n) }
            }
        }
    }

    pub fn refresh_stats(&self) -> Result<Stats, CoreError> {
        match self.get_json::<Stats>("/api/stats") {
            Ok(s) => {
                let mut cache = self.cache.lock().unwrap();
                cache.stats = Some(s.clone());
                self.save("cache.json", &*cache);
                Ok(s)
            }
            Err(e) => match self.cache.lock().unwrap().stats.clone() {
                Some(s) => Ok(s),
                None => Err(e),
            },
        }
    }

    /// 订阅源列表：全部源 + 各分类源。
    pub fn sources(&self) -> Vec<SourceInfo> {
        let cache = self.cache.lock().unwrap();
        let mut out = vec![SourceInfo {
            name: "全部应用".into(),
            url: format!("{BASE_URL}/source.json"),
            count: cache.apps.len() as i64,
        }];
        for c in &cache.categories {
            out.push(SourceInfo {
                name: c.name.clone(),
                url: c.source_url.clone(),
                count: c.count,
            });
        }
        out
    }

    // ----- 收藏 / 最近浏览 / 下载历史 -----

    pub fn favorites(&self) -> Vec<Favorite> {
        self.state.lock().unwrap().favorites.clone()
    }

    pub fn is_favorite(&self, bundle_id: String) -> bool {
        self.state
            .lock()
            .unwrap()
            .favorites
            .iter()
            .any(|f| f.bundle_id == bundle_id)
    }

    /// 切换收藏，返回切换后是否已收藏。
    pub fn toggle_favorite(&self, app: AppItem) -> bool {
        let mut st = self.state.lock().unwrap();
        if let Some(pos) = st.favorites.iter().position(|f| f.bundle_id == app.bundle_id) {
            st.favorites.remove(pos);
            self.save("state.json", &*st);
            false
        } else {
            st.favorites.insert(
                0,
                Favorite {
                    bundle_id: app.bundle_id,
                    app_id: app.id,
                    name: app.name,
                    version: app.version,
                    icon_url: app.icon_url,
                },
            );
            self.save("state.json", &*st);
            true
        }
    }

    pub fn record_browse(&self, app_id: i64) {
        let mut st = self.state.lock().unwrap();
        st.recent.retain(|&id| id != app_id);
        st.recent.insert(0, app_id);
        st.recent.truncate(30);
        self.save("state.json", &*st);
    }

    pub fn recent_apps(&self) -> Vec<AppItem> {
        let ids = self.state.lock().unwrap().recent.clone();
        let apps = self.cache.lock().unwrap().apps.clone();
        let by_id: HashMap<i64, AppItem> = apps.into_iter().map(|a| (a.id, a)).collect();
        ids.iter().filter_map(|id| by_id.get(id).cloned()).collect()
    }

    pub fn download_history(&self) -> Vec<DownloadRecord> {
        self.state.lock().unwrap().downloads.clone()
    }

    /// 删除一条下载记录（按 filename+ts 精确匹配），返回是否删到了。
    /// 本地 IPA 文件由界面层删（文件在 Documents，不归核心管）。
    pub fn delete_download(&self, filename: String, ts: i64) -> bool {
        let mut st = self.state.lock().unwrap();
        let before = st.downloads.len();
        st.downloads
            .retain(|r| !(r.filename == filename && r.ts == ts));
        let removed = st.downloads.len() != before;
        if removed {
            self.save("state.json", &*st);
        }
        removed
    }

    /// 清空全部下载记录，返回被清掉的文件名清单（界面层据此删本地文件）。
    pub fn clear_downloads(&self) -> Vec<String> {
        let mut st = self.state.lock().unwrap();
        let names: Vec<String> = st.downloads.iter().map(|r| r.filename.clone()).collect();
        st.downloads.clear();
        self.save("state.json", &*st);
        names
    }

    /// 数据缓存大小（cache.json 字节数；文件不存在为 0）。
    pub fn cache_size(&self) -> i64 {
        std::fs::metadata(self.dir.join("cache.json"))
            .map(|m| m.len() as i64)
            .unwrap_or(0)
    }

    /// 清除数据缓存：删 cache.json（下次启动/刷新重新拉取）。
    /// 内存里已加载的数据保留到本次运行结束，避免清完列表立刻变空；
    /// 不动 state.json（工单号、下载历史都在里面）。
    pub fn clear_cache(&self) {
        let _ = std::fs::remove_file(self.dir.join("cache.json"));
        let _ = std::fs::remove_file(self.dir.join("cache.json.tmp"));
    }

    /// 收藏应用是否有新版（与缓存中的最新数据比对）。
    pub fn favorite_updates(&self) -> Vec<UpdateInfo> {
        let favs = self.state.lock().unwrap().favorites.clone();
        let apps = self.cache.lock().unwrap().apps.clone();
        let by_bundle: HashMap<&str, &AppItem> =
            apps.iter().map(|a| (a.bundle_id.as_str(), a)).collect();
        favs.iter()
            .filter_map(|f| {
                let cur = by_bundle.get(f.bundle_id.as_str())?;
                if version_cmp(&cur.version, &f.version) > 0 {
                    Some(UpdateInfo {
                        bundle_id: f.bundle_id.clone(),
                        name: cur.name.clone(),
                        old_version: f.version.clone(),
                        new_version: cur.version.clone(),
                        app_id: cur.id,
                    })
                } else {
                    None
                }
            })
            .collect()
    }

    // ----- 工单 -----

    /// 本机保存的工单号（新提交/添加的在前）。
    pub fn ticket_codes(&self) -> Vec<String> {
        self.state.lock().unwrap().ticket_codes.clone()
    }

    /// 把工单号存到本机（去重，新的排前面）。
    pub fn add_ticket_code(&self, code: String) {
        let code = code.trim().to_string();
        if code.is_empty() {
            return;
        }
        let mut st = self.state.lock().unwrap();
        st.ticket_codes.retain(|c| c != &code);
        st.ticket_codes.insert(0, code);
        st.ticket_codes.truncate(100);
        self.save("state.json", &*st);
    }

    /// 提交工单，成功返回工单号并存到本机。
    /// ticket_type: app / download / feature / other
    pub fn submit_ticket(
        &self,
        ticket_type: String,
        title: String,
        body: String,
        contact: String,
    ) -> Result<String, CoreError> {
        let resp: SubmitTicketResp = self.post_json(
            "/api/tickets",
            serde_json::json!({
                "type": ticket_type,
                "title": title,
                "body": body,
                "contact": contact,
            }),
        )?;
        if !resp.ok || resp.code.is_empty() {
            return Err(CoreError::Network {
                msg: if resp.error.is_empty() {
                    "Submit ticket failed".into()
                } else {
                    resp.error
                },
            });
        }
        self.add_ticket_code(resp.code.clone());
        Ok(resp.code)
    }

    /// 按工单号拉取工单详情（含回复流）。
    pub fn fetch_ticket(&self, code: String) -> Result<Ticket, CoreError> {
        self.get_json(&format!("/api/tickets/{}", path_escape(code.trim())))
    }

    /// 给工单追加回复（已关闭的工单接口返回 400）。
    pub fn reply_ticket(&self, code: String, body: String) -> Result<(), CoreError> {
        let resp: OkResp = self.post_json(
            &format!("/api/tickets/{}/reply", path_escape(code.trim())),
            serde_json::json!({ "body": body }),
        )?;
        if resp.ok {
            Ok(())
        } else {
            Err(CoreError::Network {
                msg: if resp.error.is_empty() {
                    "Reply failed".into()
                } else {
                    resp.error
                },
            })
        }
    }

    /// 查询 App 最新版信息（版本更新提示用）。
    pub fn check_app_version(&self) -> Result<AppVersionInfo, CoreError> {
        self.get_json("/api/app-version")
    }

    /// 通用文件下载（App 更新包用）：下载 url 到 dest_dir/filename，回调进度，返回文件路径。
    pub fn download_file(
        &self,
        url: String,
        filename: String,
        dest_dir: String,
        progress: Box<dyn DownloadProgress>,
    ) -> Result<String, CoreError> {
        let resp = ureq::get(&url)
            .timeout(std::time::Duration::from_secs(600))
            .set("User-Agent", USER_AGENT)
            .call()
            .map_err(net)?;
        let total: u64 = resp
            .header("Content-Length")
            .and_then(|v| v.parse().ok())
            .unwrap_or(0);
        let safe_name: String = filename
            .chars()
            .map(|c| if c == '/' || c == ':' { '_' } else { c })
            .collect();
        let dest = PathBuf::from(&dest_dir).join(&safe_name);
        let _ = std::fs::create_dir_all(&dest_dir);
        let mut file = std::fs::File::create(&dest)
            .map_err(|e| CoreError::Storage { msg: e.to_string() })?;
        let mut reader = resp.into_reader();
        let mut buf = vec![0u8; 64 * 1024];
        let mut done: u64 = 0;
        loop {
            let n = reader.read(&mut buf).map_err(net)?;
            if n == 0 {
                break;
            }
            file.write_all(&buf[..n])
                .map_err(|e| CoreError::Storage { msg: e.to_string() })?;
            done += n as u64;
            progress.on_progress(done, total);
        }
        drop(file);
        if done == 0 {
            let _ = std::fs::remove_file(&dest);
            return Err(CoreError::Network {
                msg: "Downloaded file is empty, try again later".into(),
            });
        }
        Ok(dest.to_string_lossy().into_owned())
    }

    /// 下载 IPA 到 dest_dir，回调进度，成功后记历史并返回文件路径。
    pub fn download_ipa(
        &self,
        app: AppItem,
        dest_dir: String,
        progress: Box<dyn DownloadProgress>,
    ) -> Result<String, CoreError> {
        let resp = ureq::get(&app.download_url)
            .timeout(std::time::Duration::from_secs(600))
            .set("User-Agent", USER_AGENT)
            .call()
            .map_err(net)?;
        let total: u64 = resp
            .header("Content-Length")
            .and_then(|v| v.parse().ok())
            .unwrap_or(app.size.max(0) as u64);
        let safe_name: String = app
            .filename
            .chars()
            .map(|c| if c == '/' || c == ':' { '_' } else { c })
            .collect();
        let dest = PathBuf::from(&dest_dir).join(&safe_name);
        let _ = std::fs::create_dir_all(&dest_dir);
        let mut file = std::fs::File::create(&dest)
            .map_err(|e| CoreError::Storage { msg: e.to_string() })?;
        let mut reader = resp.into_reader();
        let mut buf = vec![0u8; 64 * 1024];
        let mut done: u64 = 0;
        loop {
            let n = reader.read(&mut buf).map_err(net)?;
            if n == 0 {
                break;
            }
            file.write_all(&buf[..n])
                .map_err(|e| CoreError::Storage { msg: e.to_string() })?;
            done += n as u64;
            progress.on_progress(done, total);
        }
        drop(file);
        if done == 0 {
            let _ = std::fs::remove_file(&dest);
            return Err(CoreError::Network {
                msg: "Downloaded file is empty; the package may still be fetching, try again later".into(),
            });
        }
        let mut st = self.state.lock().unwrap();
        st.downloads.insert(
            0,
            DownloadRecord {
                app_id: app.id,
                name: app.name.clone(),
                version: app.version.clone(),
                filename: safe_name,
                size: done as i64,
                ts: now_ts(),
            },
        );
        st.downloads.truncate(100);
        self.save("state.json", &*st);
        Ok(dest.to_string_lossy().into_owned())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn app(id: i64, name: &str, cat: &str, dl: i64, ver: &str) -> AppItem {
        AppItem {
            id,
            name: name.into(),
            bundle_id: format!("com.example.{id}"),
            version: ver.into(),
            build: "1".into(),
            min_os: "15.0".into(),
            size: 1024,
            category: cat.into(),
            cached: true,
            downloads: dl,
            filename: format!("{name}.ipa"),
            description: format!("{name} 描述"),
            source: "@x/1".into(),
            icon_url: format!("{BASE_URL}/icon/{id}"),
            download_url: format!("{BASE_URL}/download/{id}"),
            detail_url: format!("{BASE_URL}/app/{id}"),
            category_source_url: format!("{BASE_URL}/source/tools.json"),
            updated_at: id * 100,
        }
    }

    #[test]
    fn parse_real_api_samples() {
        let apps: AppsResp =
            serde_json::from_str(include_str!("../tests/apps_sample.json")).unwrap();
        assert!(apps.total > 0 && !apps.apps.is_empty());
        assert!(!apps.apps[0].bundle_id.is_empty());
        let cats: CatsResp =
            serde_json::from_str(include_str!("../tests/cats_sample.json")).unwrap();
        assert_eq!(cats.categories.len(), 5);
        let news: NewsResp =
            serde_json::from_str(include_str!("../tests/news_sample.json")).unwrap();
        assert!(!news.news.is_empty() && !news.news[0].points.is_empty());
    }

    #[test]
    fn parse_ticket_and_version_samples() {
        let t: Ticket = serde_json::from_str(
            r#"{"code":"TK20261219001","type":"download","title":"下載失敗","contact":null,
                "status":"replied","created_at":1766000000,"updated_at":"2026-12-19 18:00",
                "replies":[{"author":"user","body":"點下載沒反應","ts":1766000000},
                           {"author":"admin","body":"已修復，請重試","ts":1766003600}]}"#,
        )
        .unwrap();
        assert_eq!(t.code, "TK20261219001");
        assert_eq!(t.ticket_type, "download");
        assert_eq!(t.contact, "");
        assert_eq!(t.created_at, "1766000000");
        assert_eq!(t.replies.len(), 2);
        assert_eq!(t.replies[1].author, "admin");
        // 无回复/字段缺失也不炸
        let t2: Ticket = serde_json::from_str(r#"{"code":"X1","status":"pending"}"#).unwrap();
        assert!(t2.replies.is_empty() && t2.title.is_empty());
        let v: AppVersionInfo = serde_json::from_str(
            r#"{"version":"2.1.0","build":5,"url":"https://example.com/AppHub.ipa","notes":"新增工單"}"#,
        )
        .unwrap();
        assert_eq!(v.version, "2.1.0");
        assert_eq!(v.build, "5");
        let v2: AppVersionInfo =
            serde_json::from_str(r#"{"version":"2.1.0","build":"5","url":"u"}"#).unwrap();
        assert_eq!(v2.build, "5");
        assert_eq!(v2.notes, "");
        let r: SubmitTicketResp =
            serde_json::from_str(r#"{"ok":true,"code":"TK1"}"#).unwrap();
        assert!(r.ok && r.code == "TK1");
    }

    #[test]
    fn ticket_codes_persist_and_old_state_compat() {
        let dir = std::env::temp_dir().join(format!("apphub-test-tk-{}", now_ts()));
        std::fs::create_dir_all(&dir).unwrap();
        // 旧版 state.json（无 ticket_codes 字段）必须能读
        std::fs::write(
            dir.join("state.json"),
            r#"{"favorites":[],"recent":[1],"downloads":[]}"#,
        )
        .unwrap();
        let core = Core::new(dir.to_string_lossy().into_owned());
        assert!(core.ticket_codes().is_empty());
        core.add_ticket_code(" TK1 ".into());
        core.add_ticket_code("TK2".into());
        core.add_ticket_code("TK1".into());
        assert_eq!(core.ticket_codes(), vec!["TK1", "TK2"]);
        let core2 = Core::new(dir.to_string_lossy().into_owned());
        assert_eq!(core2.ticket_codes(), vec!["TK1", "TK2"]);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn delete_downloads_and_clear_cache() {
        let dir = std::env::temp_dir().join(format!("apphub-test-dl-{}", now_ts()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(
            dir.join("state.json"),
            r#"{"favorites":[],"recent":[],"ticket_codes":["TK9"],"downloads":[
                {"app_id":1,"name":"甲","version":"1.0","filename":"a.ipa","size":100,"ts":111},
                {"app_id":2,"name":"乙","version":"2.0","filename":"b.ipa","size":200,"ts":222},
                {"app_id":1,"name":"甲","version":"1.0","filename":"a.ipa","size":100,"ts":333}]}"#,
        )
        .unwrap();
        std::fs::write(dir.join("cache.json"), r#"{"apps":[],"categories":[],"news":[],"stats":null}"#).unwrap();
        let core = Core::new(dir.to_string_lossy().into_owned());
        assert_eq!(core.download_history().len(), 3);
        // 精确匹配 filename+ts，同名不同时间的记录不动
        assert!(core.delete_download("a.ipa".into(), 111));
        assert!(!core.delete_download("a.ipa".into(), 111));
        assert_eq!(core.download_history().len(), 2);
        // 清缓存只删 cache.json，不动工单号与下载历史
        assert!(core.cache_size() > 0);
        core.clear_cache();
        assert_eq!(core.cache_size(), 0);
        assert_eq!(core.ticket_codes(), vec!["TK9"]);
        assert_eq!(core.download_history().len(), 2);
        // 清空下载返回文件名清单且持久化
        let names = core.clear_downloads();
        assert_eq!(names, vec!["b.ipa", "a.ipa"]);
        let core2 = Core::new(dir.to_string_lossy().into_owned());
        assert!(core2.download_history().is_empty());
        assert_eq!(core2.ticket_codes(), vec!["TK9"]);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn search_and_sort() {
        let apps = vec![
            app(1, "微信增强", "社交聊天", 5, "1.0"),
            app(2, "YouTube", "影音娱乐", 50, "2.0"),
            app(3, "youtube music", "影音娱乐", 10, "3.0"),
        ];
        assert_eq!(filter_apps(&apps, "youtube", "", "downloads")[0].id, 2);
        assert_eq!(filter_apps(&apps, "", "社交聊天", "new").len(), 1);
        assert_eq!(filter_apps(&apps, "不存在", "", "new").len(), 0);
        assert_eq!(filter_apps(&apps, "", "", "name")[0].name, "YouTube");
    }

    #[test]
    fn version_compare() {
        assert_eq!(version_cmp("1.10", "1.9"), 1);
        assert_eq!(version_cmp("2.0", "2.0.0"), 0);
        assert_eq!(version_cmp("1.0", "2.0"), -1);
        assert_eq!(version_cmp("12.53", "12.53"), 0);
    }

    #[test]
    fn favorites_recent_and_updates() {
        let dir = std::env::temp_dir().join(format!("apphub-test-{}", now_ts()));
        let core = Core::new(dir.to_string_lossy().into_owned());
        let a = app(1, "测试应用", "工具与巨魔", 0, "1.0");
        assert!(core.toggle_favorite(a.clone()));
        assert!(core.is_favorite(a.bundle_id.clone()));
        core.record_browse(1);
        core.record_browse(2);
        core.record_browse(1);
        // 注入缓存：同 bundle 已更新到 1.1
        {
            let mut cache = core.cache.lock().unwrap();
            cache.apps = vec![app(9, "测试应用", "工具与巨魔", 0, "1.1")];
            // 让缓存应用与收藏同 bundle
            cache.apps[0].bundle_id = a.bundle_id.clone();
        }
        let ups = core.favorite_updates();
        assert_eq!(ups.len(), 1);
        assert_eq!(ups[0].new_version, "1.1");
        // 持久化：新实例能读回收藏
        let core2 = Core::new(dir.to_string_lossy().into_owned());
        assert_eq!(core2.favorites().len(), 1);
        assert!(!core.toggle_favorite(a));
        assert_eq!(core.favorites().len(), 0);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
