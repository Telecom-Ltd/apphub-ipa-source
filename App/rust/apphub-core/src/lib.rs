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
    favorites: Vec<Favorite>,
    recent: Vec<i64>,
    downloads: Vec<DownloadRecord>,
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
            .set("User-Agent", "YuanJi/2.0 (iOS)")
            .call()
            .map_err(net)?;
        resp.into_json::<T>()
            .map_err(|e| CoreError::Parse { msg: e.to_string() })
    }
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

    /// 下载 IPA 到 dest_dir，回调进度，成功后记历史并返回文件路径。
    pub fn download_ipa(
        &self,
        app: AppItem,
        dest_dir: String,
        progress: Box<dyn DownloadProgress>,
    ) -> Result<String, CoreError> {
        let resp = ureq::get(&app.download_url)
            .timeout(std::time::Duration::from_secs(600))
            .set("User-Agent", "YuanJi/2.0 (iOS)")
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
