const state = {
  auth: null,
  profiles: [],
  activeProfile: null,
  profileToken: localStorage.getItem("teleflix_profile_token") || "",
  pendingPinProfile: null,
  pendingAfterPinAction: null,
  newProfileColor: "#e50914",
  hubState: null,
  library: null,
  allChats: [],
  setupFilterType: "",
  setupSearch: "",
  setupSelectedIds: new Set(),
  settingsFilterType: "",
  settingsSearch: "",
  settingsSelectedIds: new Set(),
  navMode: "home", // "home" | "watchlist"
  filterChatId: "",
  searchQuery: "",
  selectedHeroKey: null,
  activeItem: null,
  lastProgressSentAt: 0,
  hlsInstance: null,
  hlsPlayingItem: null,
  hlsTracks: null,
  hlsAudioIdx: 0,
  hlsTriedFallback: false,
  hlsProbePromises: new Map(),
  pendingResumeSeconds: 0,
  botList: null,
  botConfig: null,
  subtitleTrackObj: null,
  subtitlePollTimer: null,
  addedCueKeys: new Set(),
};

const el = (id) => document.getElementById(id);

function showToast(msg) {
  const toast = el("toast");
  toast.textContent = msg;
  toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => toast.classList.add("hidden"), 2800);
}

function setButtonLoading(btn, loading, loadingText = "Loading…") {
  if (!btn) return;
  if (loading) {
    if (btn.dataset.origHtml === undefined) {
      btn.dataset.origHtml = btn.innerHTML;
    }
    btn.disabled = true;
    btn.classList.add("is-loading");
    btn.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span><span></span>`;
    btn.querySelector("span:last-child").textContent = loadingText;
  } else {
    btn.classList.remove("is-loading");
    if (btn.dataset.origHtml !== undefined) {
      btn.innerHTML = btn.dataset.origHtml;
      delete btn.dataset.origHtml;
    }
    btn.disabled = false;
  }
}

function profileHeaders() {
  return state.profileToken ? { "X-Profile-Token": state.profileToken } : {};
}

function setActiveProfileSession(profile, token = null) {
  state.activeProfile = profile || null;
  if (token !== null) {
    state.profileToken = token || "";
    if (token) {
      localStorage.setItem("teleflix_profile_token", token);
    } else {
      localStorage.removeItem("teleflix_profile_token");
    }
  }
  renderProfilePill();
  if (state.auth) renderAuthBar(state.auth);
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...profileHeaders(),
      ...(options.headers || {}),
    },
    ...options,
  });
  const contentType = resp.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await resp.json() : null;
  if (!resp.ok) {
    if (resp.status === 401 && data?.detail === "Profile selection required.") {
      setActiveProfileSession(null, "");
      if (typeof openProfilePicker === "function") {
        openProfilePicker().catch(() => {});
      }
    }
    throw new Error(data?.detail || `Request failed (${resp.status})`);
  }
  return data;
}

function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const idx = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / 1024 ** idx).toFixed(idx === 0 ? 0 : 2)} ${units[idx]}`;
}

function formatDuration(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "";
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${s}s`;
}

function formatClock(seconds) {
  if (!Number.isFinite(seconds) || seconds <= 0) return "0:00";
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function canResumeItem(item) {
  return Boolean(item && item.watch_position_seconds >= 5 && item.progress_percent < 95);
}

function formatDate(iso) {
  if (!iso) return "Unknown";
  return new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function fullStreamUrl(path) {
  return new URL(path, window.location.origin).toString();
}

function buildM3uDataUri(item) {
  const url = fullStreamUrl(item.external_stream_url);
  const content = `#EXTM3U\n#EXTINF:-1,${item.clean_title}\n${url}\n`;
  return `data:audio/x-mpegurl;charset=utf-8,${encodeURIComponent(content)}`;
}

function isLocalHost() {
  return ["localhost", "127.0.0.1", "::1"].includes(window.location.hostname);
}

function isIosDevice() {
  return /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

function isAndroidDevice() {
  return /Android/i.test(navigator.userAgent);
}

function buildAndroidIntentUrl(externalUrl, title, packageName = null) {
  const u = new URL(externalUrl);
  const scheme = u.protocol.replace(":", "");
  const hostAndPath = `${u.host}${u.pathname}${u.search}`;
  const pkg = packageName ? `package=${packageName};` : "";
  return `intent://${hostAndPath}#Intent;scheme=${scheme};action=android.intent.action.VIEW;${pkg}type=video/*;S.title=${encodeURIComponent(title)};end`;
}

async function copyToClipboard(text) {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  ta.setSelectionRange(0, text.length);
  const ok = document.execCommand("copy");
  ta.remove();
  if (!ok) throw new Error("Copy failed");
}

async function openInVlc(item, btn = null) {
  const externalUrl = fullStreamUrl(item.external_stream_url);

  if (isIosDevice()) {
    window.location.href = `vlc-x-callback://x-callback-url/stream?url=${encodeURIComponent(externalUrl)}`;
    return;
  }

  if (isAndroidDevice()) {
    window.location.href = buildAndroidIntentUrl(externalUrl, item.clean_title, "org.videolan.vlc");
    return;
  }

  if (isLocalHost()) {
    const tokenParam = new URL(externalUrl).search;
    setButtonLoading(btn, true, "Opening VLC…");
    try {
      await apiFetch(`/api/stream/${item.chat_id}/${item.message_id}/open-vlc${tokenParam}`, {
        method: "POST",
      });
      showToast(`Opening "${item.clean_title}" in VLC...`);
      return;
    } catch (err) {
      showToast(err.message);
    } finally {
      setButtonLoading(btn, false);
    }
  }

  // Fallback for remote desktop browsers
  const link = document.createElement("a");
  link.href = buildM3uDataUri(item);
  link.download = `${item.file_name}.m3u`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  showToast("Downloaded .m3u playlist for VLC.");
}

function setAlert(boxId, message = "") {
  const box = el(boxId);
  if (!message) {
    box.classList.add("hidden");
    box.textContent = "";
    return;
  }
  box.textContent = message;
  box.classList.remove("hidden");
}

function isAdminProfile() {
  return Boolean(state.activeProfile?.is_admin);
}

function renderProfilePill() {
  const btn = el("profileSwitchBtn");
  const avatar = el("profilePillAvatar");
  const nameEl = el("profilePillName");
  const prof = state.activeProfile;
  if (!prof) {
    btn.classList.add("hidden");
    return;
  }
  avatar.textContent = (prof.name || "U").trim().charAt(0).toUpperCase() || "U";
  avatar.style.background = prof.avatar_color || "#e50914";
  nameEl.textContent = prof.name;
  btn.classList.remove("hidden");
}

function showView(viewName) {
  el("profileSection").classList.toggle("hidden", viewName !== "profiles");
  el("authSection").classList.toggle("hidden", viewName !== "auth");
  el("setupSection").classList.toggle("hidden", viewName !== "setup");
  el("hubSection").classList.toggle("hidden", viewName !== "hub");

  const isHub = viewName === "hub";
  const isAdmin = isAdminProfile();
  el("hubNavLinks").classList.toggle("hidden", !isHub);
  el("hubSearchWrap").classList.toggle("hidden", !isHub);
  el("botSearchOpenBtn").classList.toggle("hidden", !isHub);
  el("syncBtn").classList.toggle("hidden", !isHub || !isAdmin);
  el("settingsBtn").classList.toggle("hidden", !isHub || !isAdmin);
  el("profileSwitchBtn").classList.toggle("hidden", !isHub || !state.activeProfile);

  const emptyText = el("hubEmptyText");
  const emptyActions = el("hubEmptyActions");
  if (emptyText && emptyActions) {
    emptyActions.classList.toggle("hidden", !isAdmin);
    emptyText.textContent = isAdmin
      ? "Your selected channels didn't have videos in the recent scan, or haven't been synced yet."
      : "No videos available yet. Ask the admin to sync channels.";
  }

  if (state.auth) renderAuthBar(state.auth);
}

function renderAuthBar(auth) {
  const userBadge = el("userBadge");
  const logoutBtn = el("logoutBtn");
  const isAdmin = isAdminProfile();
  const showAdminAuth = auth.state === "authorized" && isAdmin && !el("hubSection").classList.contains("hidden");
  const showSetupLogout = auth.state === "authorized" && isAdmin && !el("setupSection").classList.contains("hidden");
  if (showAdminAuth || showSetupLogout) {
    const name = auth.user?.username
      ? `@${auth.user.username}`
      : [auth.user?.first_name, auth.user?.last_name].filter(Boolean).join(" ") || "Connected";
    userBadge.textContent = name;
    userBadge.classList.remove("hidden");
    logoutBtn.classList.remove("hidden");
  } else {
    userBadge.classList.add("hidden");
    logoutBtn.classList.add("hidden");
  }
}

function renderAuthForm(auth) {
  showView("auth");
  el("startAuthForm").classList.add("hidden");
  el("verifyCodeForm").classList.add("hidden");
  el("verifyPasswordForm").classList.add("hidden");

  if (auth.state === "awaiting_code") {
    el("verifyCodeForm").classList.remove("hidden");
  } else if (auth.state === "awaiting_password") {
    el("verifyPasswordForm").classList.remove("hidden");
  } else {
    el("startAuthForm").classList.remove("hidden");
    el("credentialsFields").classList.toggle("hidden", Boolean(auth.has_credentials));
    if (auth.phone && !el("phoneInput").value) {
      el("phoneInput").value = auth.phone;
    }
  }
}

async function enterActiveProfile() {
  if (state.auth?.state !== "authorized") {
    renderAuthForm(state.auth);
    return;
  }
  const hubState = await apiFetch("/api/hub/state");
  state.hubState = hubState;
  if (!hubState.setup_completed) {
    if (isAdminProfile()) {
      await openOnboardingSetup();
    } else {
      showView("hub");
      renderHub({
        setup_completed: false,
        sources: [],
        hero: null,
        continue_watching: [],
        watchlist: [],
        recent: [],
        rows: [],
        items: [],
        total: 0,
      });
    }
  } else {
    state.navMode = "home";
    state.filterChatId = "";
    state.searchQuery = "";
    state.selectedHeroKey = null;
    await loadHubLibrary();
  }
}

async function selectProfileById(profileId, pin = null, afterAction = null) {
  setAlert("profilePickerAlert", "");
  const res = await apiFetch(`/api/profiles/${profileId}/select`, {
    method: "POST",
    body: JSON.stringify({ pin: pin || null }),
  });
  setActiveProfileSession(res.profile, res.profile_token);
  el("profilePinForm").classList.add("hidden");
  el("profilePinInput").value = "";
  state.pendingPinProfile = null;
  if (afterAction === "manageProfiles") {
    await enterActiveProfile();
    await openProfilesModal();
    return;
  }
  await enterActiveProfile();
}

function showPinPromptForProfile(profile, afterAction = null) {
  state.pendingPinProfile = profile;
  state.pendingAfterPinAction = afterAction;
  setAlert("profilePickerAlert", "");
  const av = el("pinPromptAvatar");
  av.textContent = (profile.name || "U").trim().charAt(0).toUpperCase() || "U";
  av.style.background = profile.avatar_color || "#e50914";
  el("pinPromptTitle").textContent = `Enter PIN for ${profile.name}`;
  el("profilePinInput").value = "";
  el("profilePinForm").classList.remove("hidden");
  el("profilePinInput").focus();
}

function renderProfilePicker() {
  const grid = el("profileCardsGrid");
  grid.innerHTML = "";
  for (const p of state.profiles) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "profile-card";
    card.onclick = async () => {
      if (p.has_pin) {
        showPinPromptForProfile(p, null);
        return;
      }
      try {
        await selectProfileById(p.id, null, null);
      } catch (err) {
        setAlert("profilePickerAlert", err.message);
      }
    };

    const tile = document.createElement("div");
    tile.className = "profile-avatar-tile";
    tile.style.background = p.avatar_color || "#e50914";
    tile.textContent = (p.name || "U").trim().charAt(0).toUpperCase() || "U";
    if (p.has_pin) {
      const lock = document.createElement("span");
      lock.className = "profile-lock-badge";
      lock.textContent = "🔒";
      tile.appendChild(lock);
    }

    const nameEl = document.createElement("div");
    nameEl.className = "profile-card-name";
    nameEl.textContent = p.name;

    card.append(tile, nameEl);
    if (p.is_admin) {
      const badge = document.createElement("span");
      badge.className = "profile-role-badge";
      badge.textContent = "Admin";
      card.appendChild(badge);
    }
    grid.appendChild(card);
  }
}

async function openProfilePicker() {
  stopPlayer();
  setAlert("profilePickerAlert", "");
  el("profilePinForm").classList.add("hidden");
  state.pendingPinProfile = null;
  state.pendingAfterPinAction = null;
  const profilesRes = await apiFetch("/api/profiles");
  state.profiles = profilesRes.profiles || [];
  renderProfilePicker();
  showView("profiles");
}

async function bootstrap() {
  const [auth, profilesRes] = await Promise.all([
    apiFetch("/api/auth/status"),
    apiFetch("/api/profiles"),
  ]);
  state.auth = auth;
  state.profiles = profilesRes.profiles || [];
  setActiveProfileSession(profilesRes.active_profile || null, null);

  if (profilesRes.selection_required) {
    renderProfilePicker();
    showView("profiles");
    return;
  }

  if (auth.state !== "authorized") {
    renderAuthForm(auth);
    return;
  }

  await enterActiveProfile();
}

/* ---------- Source Picker (shared by Onboarding Setup & Settings Modal) ---------- */

async function fetchAllChats() {
  const all = [];
  let offset = 0;
  const pageSize = 200;
  for (let page = 0; page < 5; page += 1) {
    const data = await apiFetch(`/api/chats?limit=${pageSize}&offset=${offset}`);
    const items = data.items || [];
    all.push(...items);
    if (!data.has_more || items.length === 0) break;
    offset += items.length;
  }
  state.allChats = all;
}

function renderSourcePicker({ gridId, countId, searchText, filterType, selectedSet, submitBtnId }) {
  const grid = el(gridId);
  grid.innerHTML = "";
  const allowedTypes = filterType ? new Set(filterType.split(",")) : null;
  const query = searchText.trim().toLowerCase();

  const filtered = state.allChats.filter((c) => {
    if (allowedTypes && !allowedTypes.has(c.chat_type)) return false;
    if (query) {
      const hay = `${c.title} ${c.username || ""} ${c.id}`.toLowerCase();
      if (!hay.includes(query)) return false;
    }
    return true;
  });

  if (filtered.length === 0) {
    const empty = document.createElement("p");
    empty.className = "muted small";
    empty.textContent = "No matching channels or chats found.";
    grid.appendChild(empty);
  } else {
    for (const chat of filtered) {
      const card = document.createElement("div");
      const isSelected = selectedSet.has(chat.id);
      card.className = `source-card${isSelected ? " selected" : ""}`;
      card.onclick = () => {
        if (selectedSet.has(chat.id)) selectedSet.delete(chat.id);
        else selectedSet.add(chat.id);
        renderSourcePicker({ gridId, countId, searchText, filterType, selectedSet, submitBtnId });
      };

      const check = document.createElement("span");
      check.className = "source-check";
      check.textContent = isSelected ? "✓" : "";

      const info = document.createElement("div");
      info.className = "source-info";

      const title = document.createElement("div");
      title.className = "source-title";
      title.textContent = chat.title;

      const sub = document.createElement("div");
      sub.className = "source-sub";
      sub.textContent = chat.username ? `${chat.chat_type} • @${chat.username}` : chat.chat_type;

      info.appendChild(title);
      info.appendChild(sub);
      card.appendChild(check);
      card.appendChild(info);
      grid.appendChild(card);
    }
  }

  el(countId).textContent = `${selectedSet.size} source(s) selected`;
  if (submitBtnId) {
    el(submitBtnId).disabled = selectedSet.size === 0;
  }
}

async function openOnboardingSetup() {
  showView("setup");
  setAlert("setupAlert", "");
  state.setupSelectedIds = new Set();
  el("setupChatGrid").innerHTML = `<p class="muted small">Loading your Telegram channels & chats...</p>`;
  try {
    await fetchAllChats();
    renderSourcePicker({
      gridId: "setupChatGrid",
      countId: "setupSelectedCount",
      searchText: state.setupSearch,
      filterType: state.setupFilterType,
      selectedSet: state.setupSelectedIds,
      submitBtnId: "completeSetupBtn",
    });
  } catch (err) {
    setAlert("setupAlert", err.message);
  }
}

async function openSettingsModal() {
  setAlert("settingsAlert", "");
  el("settingsModal").classList.remove("hidden");
  el("settingsChatGrid").innerHTML = `<p class="muted small">Loading channels & chats...</p>`;
  const currentIds = (state.library?.sources || state.hubState?.sources || []).map((s) => s.chat_id);
  state.settingsSelectedIds = new Set(currentIds);

  try {
    const [hubState] = await Promise.all([
      apiFetch("/api/hub/state"),
      fetchAllChats(),
    ]);
    state.hubState = hubState;
    const tmdbStatus = hubState.tmdb_configured ? "TMDB active" : "TMDB not set";
    const ffmpegStatus = hubState.ffmpeg_available
      ? "ffmpeg frame extraction active"
      : "ffmpeg not installed (run 'brew install ffmpeg' to extract frames from files without thumbnails)";
    el("previewStatusNote").textContent = `Preview engines: ${tmdbStatus} • Adjacent Telegram posters active • ${ffmpegStatus}`;

    // Drop any previously saved IDs that no longer exist in accessible Telegram chats
    const accessibleIds = new Set(state.allChats.map((c) => c.id));
    for (const id of Array.from(state.settingsSelectedIds)) {
      if (!accessibleIds.has(id)) {
        state.settingsSelectedIds.delete(id);
      }
    }

    renderSourcePicker({
      gridId: "settingsChatGrid",
      countId: "settingsSelectedCount",
      searchText: state.settingsSearch,
      filterType: state.settingsFilterType,
      selectedSet: state.settingsSelectedIds,
      submitBtnId: null,
    });
  } catch (err) {
    setAlert("settingsAlert", err.message);
  }
}

/* ---------- Netflix TeleFlix Rendering ---------- */

async function loadHubLibrary() {
  showView("hub");
  const params = new URLSearchParams();
  if (state.filterChatId) params.set("chat_id", state.filterChatId);
  if (state.searchQuery.trim()) params.set("search", state.searchQuery.trim());
  if (state.navMode === "watchlist") params.set("watchlist_only", "true");

  const data = await apiFetch(`/api/hub/library?${params.toString()}`);
  state.library = data;
  renderSourceDropdown(data.sources);
  renderHub(data);
}

function renderSourceDropdown(sources) {
  const select = el("sourceFilterSelect");
  const prev = state.filterChatId;
  select.innerHTML = `<option value="">All Sources (${sources.length})</option>`;
  for (const s of sources) {
    const opt = document.createElement("option");
    opt.value = String(s.chat_id);
    opt.textContent = `${s.title} (${s.item_count})`;
    select.appendChild(opt);
  }
  select.value = sources.some((s) => String(s.chat_id) === prev) ? prev : "";
  state.filterChatId = select.value;
}

function bestPreviewImage(item) {
  return item.tmdb_backdrop_url || item.tmdb_poster_url || item.preview_url || null;
}

function selectHero(item) {
  state.selectedHeroKey = item ? `${item.chat_id}:${item.message_id}` : null;
  renderHero(item);
}

function createMovieCard(item) {
  const card = document.createElement("article");
  card.className = "movie-card";
  card.onclick = () => {
    selectHero(item);
    openDetailModal(item, false);
  };

  const poster = document.createElement("div");
  poster.className = "card-poster";

  const imgSrc = bestPreviewImage(item);
  if (imgSrc) {
    const img = document.createElement("img");
    img.loading = "lazy";
    img.src = imgSrc;
    img.alt = item.clean_title;
    img.onerror = () => {
      if (img.src !== item.preview_url && item.preview_url && !img.dataset.triedFallback) {
        img.dataset.triedFallback = "1";
        img.src = item.preview_url;
        return;
      }
      img.replaceWith(Object.assign(document.createElement("div"), {
        className: "poster-fallback",
        textContent: item.clean_title,
      }));
    };
    poster.appendChild(img);
  } else {
    const fb = document.createElement("div");
    fb.className = "poster-fallback";
    fb.textContent = item.clean_title;
    poster.appendChild(fb);
  }

  if (item.quality) {
    const q = document.createElement("span");
    q.className = "card-pill-tl";
    q.textContent = item.quality.toUpperCase();
    poster.appendChild(q);
  }

  const dur = formatDuration(item.duration_seconds);
  if (dur || !item.browser_playable) {
    const br = document.createElement("span");
    br.className = "card-pill-br";
    br.textContent = dur || "VLC";
    poster.appendChild(br);
  }

  if (item.progress_percent > 1) {
    const track = document.createElement("div");
    track.className = "progress-track";
    const fill = document.createElement("div");
    fill.className = "progress-fill";
    fill.style.width = `${Math.min(100, item.progress_percent)}%`;
    track.appendChild(fill);
    poster.appendChild(track);
  }

  const info = document.createElement("div");
  info.className = "card-info";

  const title = document.createElement("h3");
  title.className = "card-title";
  title.textContent = item.clean_title;

  const sub = document.createElement("div");
  sub.className = "card-sub";
  const parts = [
    item.release_year,
    formatBytes(item.file_size),
    item.chat_name,
  ].filter(Boolean);
  sub.textContent = parts.join(" • ");

  info.appendChild(title);
  info.appendChild(sub);
  card.appendChild(poster);
  card.appendChild(info);
  return card;
}

function renderHero(hero) {
  const section = el("heroSection");
  if (!hero) {
    section.classList.add("hidden");
    return;
  }
  section.classList.remove("hidden");

  const backdrop = el("heroBackdrop");
  const heroImg = bestPreviewImage(hero);
  backdrop.style.backgroundImage = heroImg
    ? `url("${heroImg}")`
    : "linear-gradient(135deg, #2b0b12 0%, #11111a 100%)";

  const badges = el("heroBadges");
  badges.innerHTML = "";
  const badgeList = [
    hero.quality ? { text: hero.quality.toUpperCase(), cls: "quality" } : null,
    hero.release_year ? { text: String(hero.release_year), cls: "" } : null,
    hero.tmdb_rating ? { text: `★ ${hero.tmdb_rating}`, cls: "" } : null,
    { text: hero.chat_name, cls: "" },
    !hero.browser_playable ? { text: "VLC Recommended", cls: "vlc" } : null,
  ].filter(Boolean);

  for (const b of badgeList) {
    const span = document.createElement("span");
    span.className = `tag-badge ${b.cls}`;
    span.textContent = b.text;
    badges.appendChild(span);
  }

  el("heroTitle").textContent = hero.clean_title;
  el("heroMeta").textContent = [
    hero.tmdb_genres?.length ? hero.tmdb_genres.slice(0, 3).join(", ") : null,
    formatDuration(hero.duration_seconds),
    formatBytes(hero.file_size),
    hero.resolved_mime_type,
    formatDate(hero.upload_date),
  ].filter(Boolean).join(" • ");

  const cap = el("heroCaption");
  const overview = hero.tmdb_overview || hero.caption;
  if (overview) {
    cap.textContent = overview;
    cap.classList.remove("hidden");
  } else {
    cap.classList.add("hidden");
  }

  el("heroWatchlistBtn").textContent = hero.in_watchlist ? "✓ In My List" : "+ My List";
  const heroResume = canResumeItem(hero);
  el("heroPlayBtn").textContent = heroResume ? `▶ Resume ${formatClock(hero.watch_position_seconds)}` : "▶ Play";
  el("heroRestartBtn").classList.toggle("hidden", !heroResume);
  el("heroPlayBtn").onclick = () => openDetailModal(hero, true, false);
  el("heroRestartBtn").onclick = () => openDetailModal(hero, true, true);
  el("heroVlcBtn").onclick = () => openInVlc(hero, el("heroVlcBtn"));
  el("heroInfoBtn").onclick = () => openDetailModal(hero, false, false);
  el("heroWatchlistBtn").onclick = () => toggleWatchlist(hero, el("heroWatchlistBtn"));
}

function renderHub(data) {
  const isFiltered = Boolean(state.filterChatId || state.searchQuery.trim() || state.navMode === "watchlist");
  const rowsContainer = el("hubRowsContainer");
  const gridSection = el("hubGridSection");
  const emptyState = el("hubEmptyState");

  rowsContainer.innerHTML = "";
  el("hubGrid").innerHTML = "";

  if (!isFiltered && data.items.length === 0) {
    el("heroSection").classList.add("hidden");
    gridSection.classList.add("hidden");
    emptyState.classList.remove("hidden");
    return;
  }
  emptyState.classList.add("hidden");

  if (isFiltered) {
    el("heroSection").classList.add("hidden");
    gridSection.classList.remove("hidden");
    el("hubGridTitle").textContent =
      state.navMode === "watchlist"
        ? `My List (${data.total})`
        : `Matching Videos (${data.total})`;
    if (data.items.length === 0) {
      el("hubGrid").innerHTML = `<p class="muted">No videos match your filter.</p>`;
    } else {
      for (const item of data.items) {
        el("hubGrid").appendChild(createMovieCard(item));
      }
    }
    return;
  }

  gridSection.classList.add("hidden");
  const selectedHero = state.selectedHeroKey
    ? data.items.find((i) => `${i.chat_id}:${i.message_id}` === state.selectedHeroKey)
    : null;
  renderHero(selectedHero || data.hero);

  for (const row of data.rows) {
    const rowEl = document.createElement("div");
    rowEl.className = "carousel-row";

    const header = document.createElement("div");
    header.className = "row-header";
    const h2 = document.createElement("h2");
    h2.className = "row-title";
    h2.textContent = row.title;
    header.appendChild(h2);

    const track = document.createElement("div");
    track.className = "carousel-track";
    for (const item of row.items) {
      track.appendChild(createMovieCard(item));
    }

    rowEl.appendChild(header);
    rowEl.appendChild(track);
    rowsContainer.appendChild(rowEl);
  }
}

/* ---------- Detail Modal & Browser Playback ---------- */

function setPlayerLoading(isLoading, text = "Loading stream…", previewItem = null) {
  const overlay = el("playerLoadingOverlay");
  if (!overlay) return;
  el("playerLoadingText").textContent = text;
  if (!isLoading) {
    overlay.style.backgroundImage = "";
  } else if (previewItem) {
    const bg = bestPreviewImage(previewItem);
    if (bg) {
      overlay.style.backgroundImage = `linear-gradient(rgba(10, 10, 16, 0.48), rgba(10, 10, 16, 0.72)), url("${bg}")`;
    }
  }
  overlay.classList.toggle("hidden", !isLoading);
}

function stopSubtitlePolling() {
  if (state.subtitlePollTimer) {
    clearInterval(state.subtitlePollTimer);
    state.subtitlePollTimer = null;
  }
}

function clearSubtitleTrack() {
  stopSubtitlePolling();
  state.addedCueKeys.clear();
  if (state.subtitleTrackObj) {
    const cues = Array.from(state.subtitleTrackObj.cues || []);
    for (const c of cues) {
      try {
        state.subtitleTrackObj.removeCue(c);
      } catch {
        // Ignore
      }
    }
    state.subtitleTrackObj.mode = "disabled";
  }
}

function stopPlayer() {
  const video = el("videoPlayer");
  setPlayerLoading(false);
  clearSubtitleTrack();
  state.pendingResumeSeconds = 0;
  if (state.hlsInstance) {
    state.hlsInstance.destroy();
    state.hlsInstance = null;
  }
  if (state.hlsPlayingItem) {
    const prev = state.hlsPlayingItem;
    state.hlsPlayingItem = null;
    const tokenParam = new URL(fullStreamUrl(prev.stream_url)).search;
    fetch(`/api/hls/${prev.chat_id}/${prev.message_id}/stop${tokenParam}`, {
      method: "POST",
      keepalive: true,
    }).catch(() => {});
  }
  state.hlsTracks = null;
  state.hlsAudioIdx = 0;
  el("modalPlayerWrap").classList.remove("app-fullscreen");
  el("audioTrackWrap").classList.add("hidden");
  el("subtitleTrackWrap").classList.add("hidden");
  el("hlsStatusText").textContent = "";
  video.pause();
  video.removeAttribute("src");
  video.load();
}

function openDetailModal(item, autoPlay = false, startOver = false) {
  state.activeItem = item;
  const modal = el("detailModal");
  const playerWrap = el("modalPlayerWrap");
  const banner = el("modalHeroPreview");
  const thumbImg = el("modalThumbImg");
  const warning = el("playerWarning");
  const caption = el("modalCaption");

  stopPlayer();
  playerWrap.classList.add("hidden");
  banner.classList.remove("hidden");

  const modalImg = bestPreviewImage(item);
  if (modalImg) {
    thumbImg.src = modalImg;
    thumbImg.classList.remove("hidden");
  } else {
    thumbImg.classList.add("hidden");
  }

  const badges = el("modalBadges");
  badges.innerHTML = "";
  if (item.quality) {
    const b = document.createElement("span");
    b.className = "tag-badge quality";
    b.textContent = item.quality.toUpperCase();
    badges.appendChild(b);
  }
  if (item.release_year) {
    const b = document.createElement("span");
    b.className = "tag-badge";
    b.textContent = String(item.release_year);
    badges.appendChild(b);
  }
  if (item.tmdb_rating) {
    const b = document.createElement("span");
    b.className = "tag-badge";
    b.textContent = `★ ${item.tmdb_rating}`;
    badges.appendChild(b);
  }
  const srcBadge = document.createElement("span");
  srcBadge.className = "tag-badge";
  srcBadge.textContent = item.chat_name;
  badges.appendChild(srcBadge);

  el("modalTitle").textContent = item.clean_title;
  el("modalWatchlistBtn").textContent = item.in_watchlist ? "✓ In My List" : "+ My List";

  if (!item.browser_playable && item.streaming_note) {
    warning.textContent = item.streaming_note;
    warning.classList.remove("hidden");
  } else {
    warning.classList.add("hidden");
  }

  const modalOverview = item.tmdb_overview || item.caption;
  if (modalOverview) {
    caption.textContent = modalOverview;
    caption.classList.remove("hidden");
  } else {
    caption.classList.add("hidden");
  }

  const metaGrid = el("modalMetaGrid");
  metaGrid.innerHTML = "";
  const entries = [
    ["Original File", item.file_name],
    ["File Size", formatBytes(item.file_size)],
    ["MIME Type", item.resolved_mime_type],
    ["Duration", formatDuration(item.duration_seconds) || "Unknown"],
    ["Resolution", item.width && item.height ? `${item.width}×${item.height}` : "Unknown"],
    ["Genres", item.tmdb_genres?.length ? item.tmdb_genres.join(", ") : "—"],
    ["Telegram Msg", `#${item.message_id}`],
    ["Source Channel", item.chat_name],
    ["Uploaded", formatDate(item.upload_date)],
  ];
  for (const [label, val] of entries) {
    const div = document.createElement("div");
    div.className = "detail-meta-item";
    div.innerHTML = `<span></span><strong></strong>`;
    div.querySelector("span").textContent = label;
    div.querySelector("strong").textContent = val;
    metaGrid.appendChild(div);
  }

  const externalUrl = fullStreamUrl(item.external_stream_url);
  el("modalStreamUrl").textContent = externalUrl;
  el("modalM3uLink").href = buildM3uDataUri(item);
  el("modalM3uLink").download = `${item.file_name}.m3u`;

  const mxLink = el("modalMxLink");
  if (isAndroidDevice()) {
    mxLink.href = buildAndroidIntentUrl(externalUrl, item.clean_title);
    mxLink.classList.remove("hidden");
  } else {
    mxLink.classList.add("hidden");
  }

  const modalResume = canResumeItem(item);
  el("modalPlayBtn").textContent = modalResume
    ? `▶ Resume (${formatClock(item.watch_position_seconds)})`
    : "▶ Play in Browser";
  el("modalRestartBtn").classList.toggle("hidden", !modalResume);

  el("modalPlayBtn").onclick = () => startBrowserPlayback(item, false, false);
  el("modalRestartBtn").onclick = () => startBrowserPlayback(item, false, true);
  const hlsBtn = el("modalHlsBtn");
  hlsBtn.classList.toggle("hidden", !item.browser_playable);
  hlsBtn.onclick = () => startBrowserPlayback(item, true, false);
  el("modalVlcBtn").onclick = () => openInVlc(item, el("modalVlcBtn"));
  el("modalWatchlistBtn").onclick = () => toggleWatchlist(item, el("modalWatchlistBtn"));
  el("modalCopyUrlBtn").onclick = async () => {
    try {
      await copyToClipboard(externalUrl);
      showToast("Stream URL copied for VLC / MX Player");
    } catch {
      showToast("Select and copy the URL below manually.");
    }
  };

  modal.classList.remove("hidden");
  if (autoPlay) {
    startBrowserPlayback(item, false, startOver);
  } else {
    prefetchHlsTracks(item);
  }
}

function applyPendingSeek() {
  const target = state.pendingResumeSeconds;
  if (!target || target <= 2) return;
  const video = el("videoPlayer");
  try {
    if (video.seekable && video.seekable.length > 0) {
      const end = video.seekable.end(video.seekable.length - 1);
      if (end >= target || video.readyState >= 2) {
        video.currentTime = target;
        state.pendingResumeSeconds = 0;
      }
    } else if (video.readyState >= 2) {
      video.currentTime = target;
      state.pendingResumeSeconds = 0;
    }
  } catch {
    // Retry on next media event
  }
}

function attachHlsStream(playlistUrl, resumeSeconds) {
  const video = el("videoPlayer");
  if (state.hlsInstance) {
    state.hlsInstance.destroy();
    state.hlsInstance = null;
  }

  state.pendingResumeSeconds = resumeSeconds > 2 ? resumeSeconds : 0;
  const keepBackdrop = el("videoPlayer").readyState < 2 ? state.activeItem : null;
  setPlayerLoading(
    true,
    resumeSeconds > 2 ? `Resuming at ${formatClock(resumeSeconds)}…` : "Buffering video…",
    keepBackdrop
  );

  const canNativeHls = Boolean(video.canPlayType("application/vnd.apple.mpegurl"));
  if (canNativeHls) {
    video.src = playlistUrl;
    video.onloadedmetadata = () => {
      applyPendingSeek();
      applySubtitleSelection();
    };
    video.oncanplay = () => {
      applyPendingSeek();
      applySubtitleSelection();
    };
    video.play().catch(() => {});
    return;
  }

  if (window.Hls && window.Hls.isSupported()) {
    const hls = new window.Hls({
      startPosition: resumeSeconds > 2 ? resumeSeconds : -1,
      enableWebVTT: true,
      renderTextTracksNatively: true,
    });
    state.hlsInstance = hls;
    hls.loadSource(playlistUrl);
    hls.attachMedia(video);
    hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
      state.pendingResumeSeconds = 0;
      applySubtitleSelection();
      video.play().catch(() => {});
    });
    hls.on(window.Hls.Events.SUBTITLE_TRACKS_UPDATED, () => {
      applySubtitleSelection();
    });
    hls.on(window.Hls.Events.LEVEL_LOADED, () => {
      applySubtitleSelection();
    });
    return;
  }

  setPlayerLoading(false);
  el("hlsStatusText").textContent = "HLS not supported in this browser; try Open in VLC.";
}

function populateHlsSelectors(tracks, item) {
  const audioWrap = el("audioTrackWrap");
  const subWrap = el("subtitleTrackWrap");
  const audioSel = el("audioTrackSelect");
  const subSel = el("subtitleTrackSelect");

  audioSel.innerHTML = "";
  if (tracks.audio_tracks.length === 0) {
    audioSel.add(new Option("Default Audio", "0"));
    audioSel.disabled = true;
  } else {
    audioSel.disabled = tracks.audio_tracks.length <= 1;
    for (const a of tracks.audio_tracks) {
      audioSel.add(new Option(a.label, String(a.index)));
    }
  }
  audioSel.value = String(state.hlsAudioIdx);
  audioWrap.classList.remove("hidden");

  subSel.innerHTML = "";
  subSel.add(new Option("Off", "-1"));
  const textSubs = tracks.subtitle_tracks.filter((s) => s.is_text);
  for (const s of textSubs) {
    subSel.add(new Option(s.label, String(s.index)));
  }
  for (const s of tracks.subtitle_tracks.filter((s) => !s.is_text)) {
    const opt = new Option(s.label, "-1");
    opt.disabled = true;
    subSel.add(opt);
  }
  const savedSub = item?.selected_subtitle_idx;
  const hasSaved =
    savedSub !== null &&
    savedSub !== undefined &&
    (savedSub === -1 || textSubs.some((s) => s.index === savedSub));
  if (hasSaved) {
    subSel.value = String(savedSub);
  } else {
    subSel.value = textSubs.length > 0 ? String(textSubs[0].index) : "-1";
  }
  subWrap.classList.remove("hidden");
}

function ensureTextTrack(label = "Subtitles") {
  const video = el("videoPlayer");
  if (!state.subtitleTrackObj) {
    state.subtitleTrackObj = video.addTextTrack("subtitles", label, "en");
  }
  return state.subtitleTrackObj;
}

async function fetchAndSyncSubtitleCues() {
  const item = state.hlsPlayingItem;
  if (!item) return;
  const subIdx = Number(el("subtitleTrackSelect").value);
  if (!Number.isInteger(subIdx) || subIdx < 0) return;

  const tokenParam = new URL(fullStreamUrl(item.stream_url)).search;
  const qAmp = tokenParam ? tokenParam.replace("?", "&") : "";
  try {
    const data = await apiFetch(
      `/api/hls/${item.chat_id}/${item.message_id}/subtitles/${subIdx}/cues?audio=${state.hlsAudioIdx}${qAmp}`
    );
    const track = ensureTextTrack();
    track.mode = "showing";
    const CueClass = window.VTTCue || window.TextTrackCue;
    for (const c of data.cues || []) {
      const key = `${c.start.toFixed(2)}|${c.end.toFixed(2)}|${c.text}`;
      if (state.addedCueKeys.has(key)) continue;
      state.addedCueKeys.add(key);
      try {
        track.addCue(new CueClass(c.start, c.end, c.text));
      } catch {
        // Ignore malformed cue
      }
    }
  } catch {
    // Retry on next poll
  }
}

function applySubtitleSelection({ resetCues = false } = {}) {
  const val = Number(el("subtitleTrackSelect").value);
  if (resetCues) {
    clearSubtitleTrack();
  }
  if (!Number.isInteger(val) || val < 0) {
    stopSubtitlePolling();
    if (state.subtitleTrackObj) {
      state.subtitleTrackObj.mode = "disabled";
    }
    return;
  }

  const track = ensureTextTrack();
  track.mode = "showing";
  fetchAndSyncSubtitleCues();
  if (!state.subtitlePollTimer) {
    state.subtitlePollTimer = setInterval(fetchAndSyncSubtitleCues, 2000);
  }
}

async function saveTrackPreferences(item, prefs) {
  if (!item) return;
  if (prefs.audio_idx !== undefined && prefs.audio_idx !== null) {
    item.selected_audio_idx = prefs.audio_idx;
  }
  if (prefs.subtitle_idx !== undefined && prefs.subtitle_idx !== null) {
    item.selected_subtitle_idx = prefs.subtitle_idx;
  }
  try {
    await fetch(`/api/hub/media/${item.chat_id}/${item.message_id}/tracks`, {
      method: "POST",
      keepalive: true,
      headers: { "Content-Type": "application/json", ...profileHeaders() },
      body: JSON.stringify(prefs),
    });
  } catch {
    // Non-fatal track preference save
  }
}

function fetchHlsTracksCached(item) {
  const key = `${item.chat_id}:${item.message_id}`;
  const existing = state.hlsProbePromises.get(key);
  if (existing) return existing;

  const tokenParam = new URL(fullStreamUrl(item.stream_url)).search;
  const req = apiFetch(`/api/hls/${item.chat_id}/${item.message_id}/tracks${tokenParam}`).catch(
    (err) => {
      state.hlsProbePromises.delete(key);
      throw err;
    }
  );
  state.hlsProbePromises.set(key, req);
  return req;
}

function prefetchHlsTracks(item) {
  fetchHlsTracksCached(item).catch(() => {});
}

async function startHlsPlayback(item, resumeSeconds) {
  const statusText = el("hlsStatusText");
  const warning = el("playerWarning");
  const playBtn = el("modalPlayBtn");

  setButtonLoading(playBtn, true, "Starting HLS…");
  setPlayerLoading(true, "Inspecting audio & subtitle tracks…", item);
  statusText.textContent = "Probing audio & subtitles…";
  warning.classList.add("hidden");

  const tokenParam = new URL(fullStreamUrl(item.stream_url)).search;
  try {
    const tracks = await fetchHlsTracksCached(item);
    state.hlsPlayingItem = item;
    state.hlsTracks = tracks;
    const maxAudioIdx = Math.max(0, tracks.audio_tracks.length - 1);
    const savedAudio = Number.isInteger(item.selected_audio_idx) ? item.selected_audio_idx : 0;
    state.hlsAudioIdx = Math.min(Math.max(0, savedAudio), maxAudioIdx);
    populateHlsSelectors(tracks, item);
    statusText.textContent = "FFmpeg HLS active";
    const qAmp = tokenParam ? tokenParam.replace("?", "&") : "";
    const masterUrl = fullStreamUrl(
      `/api/hls/${item.chat_id}/${item.message_id}/master.m3u8?audio=${state.hlsAudioIdx}${qAmp}`
    );
    attachHlsStream(masterUrl, resumeSeconds);
  } catch (err) {
    setPlayerLoading(false);
    statusText.textContent = `HLS unavailable: ${err.message}`;
    warning.textContent = `Could not start HLS transcode (${err.message}). Try Open in VLC.`;
    warning.classList.remove("hidden");
  } finally {
    setButtonLoading(playBtn, false);
  }
}

function startBrowserPlayback(item, forceHls = false, startOver = false) {
  const video = el("videoPlayer");
  stopPlayer();
  el("modalHeroPreview").classList.add("hidden");
  el("modalPlayerWrap").classList.remove("hidden");
  state.hlsTriedFallback = false;

  const resumePos = !startOver && canResumeItem(item) ? item.watch_position_seconds : 0;

  if (forceHls || !item.browser_playable) {
    startHlsPlayback(item, resumePos);
    return;
  }

  state.pendingResumeSeconds = resumePos;
  setPlayerLoading(
    true,
    resumePos > 2 ? `Resuming at ${formatClock(resumePos)}…` : "Loading stream…",
    item
  );
  el("hlsStatusText").textContent = "Direct HTML5 stream";
  video.src = fullStreamUrl(item.stream_url);
  video.onloadedmetadata = applyPendingSeek;
  video.oncanplay = applyPendingSeek;
  video.play().catch(() => {});
}

async function persistProgress(item, positionSeconds, durationSeconds) {
  if (!item || !Number.isFinite(positionSeconds) || positionSeconds <= 0) return;
  const effDur = Number.isFinite(durationSeconds) && durationSeconds > 0
    ? durationSeconds
    : item.duration_seconds || null;

  item.watch_position_seconds = positionSeconds;
  if (effDur && effDur > 0) {
    item.watch_duration_seconds = effDur;
    item.progress_percent = Math.min(100, Math.round((positionSeconds / effDur) * 1000) / 10);
  }

  try {
    await fetch(`/api/hub/media/${item.chat_id}/${item.message_id}/progress`, {
      method: "POST",
      keepalive: true,
      headers: { "Content-Type": "application/json", ...profileHeaders() },
      body: JSON.stringify({
        position_seconds: positionSeconds,
        duration_seconds: effDur,
      }),
    });
  } catch {
    // Non-fatal background progress update
  }
}

async function toggleWatchlist(item, btn = null) {
  const nextVal = !item.in_watchlist;
  setButtonLoading(btn, true, "Saving…");
  try {
    await apiFetch(`/api/hub/media/${item.chat_id}/${item.message_id}/watchlist`, {
      method: "POST",
      body: JSON.stringify({ in_watchlist: nextVal }),
    });
    item.in_watchlist = nextVal;
    showToast(nextVal ? `Added "${item.clean_title}" to My List` : `Removed "${item.clean_title}" from My List`);
    await loadHubLibrary();
    if (state.activeItem && state.activeItem.message_id === item.message_id && state.activeItem.chat_id === item.chat_id) {
      el("modalWatchlistBtn").textContent = nextVal ? "✓ In My List" : "+ My List";
    }
  } catch (err) {
    showToast(err.message);
  } finally {
    setButtonLoading(btn, false);
  }
}

/* ---------- Event Listeners ---------- */

el("startAuthForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  setAlert("authAlert", "");
  const btn = el("sendCodeBtn");
  const payload = { phone: el("phoneInput").value.trim() };
  const apiId = el("apiIdInput").value.trim();
  const apiHash = el("apiHashInput").value.trim();
  if (apiId) payload.api_id = Number(apiId);
  if (apiHash) payload.api_hash = apiHash;

  setButtonLoading(btn, true, "Sending code…");
  try {
    const auth = await apiFetch("/api/auth/start", { method: "POST", body: JSON.stringify(payload) });
    state.auth = auth;
    renderAuthBar(auth);
    if (auth.state === "authorized") await bootstrap();
    else renderAuthForm(auth);
  } catch (err) {
    setAlert("authAlert", err.message);
  } finally {
    setButtonLoading(btn, false);
  }
});

el("verifyCodeForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  setAlert("authAlert", "");
  const btn = el("verifyCodeBtn");
  setButtonLoading(btn, true, "Verifying…");
  try {
    const auth = await apiFetch("/api/auth/verify-code", {
      method: "POST",
      body: JSON.stringify({ code: el("otpInput").value.trim() }),
    });
    state.auth = auth;
    el("otpInput").value = "";
    renderAuthBar(auth);
    if (auth.state === "authorized") await bootstrap();
    else renderAuthForm(auth);
  } catch (err) {
    setAlert("authAlert", err.message);
  } finally {
    setButtonLoading(btn, false);
  }
});

el("verifyPasswordForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  setAlert("authAlert", "");
  const btn = el("verifyPasswordBtn");
  setButtonLoading(btn, true, "Unlocking…");
  try {
    const auth = await apiFetch("/api/auth/verify-password", {
      method: "POST",
      body: JSON.stringify({ password: el("passwordInput").value }),
    });
    state.auth = auth;
    el("passwordInput").value = "";
    renderAuthBar(auth);
    if (auth.state === "authorized") await bootstrap();
    else renderAuthForm(auth);
  } catch (err) {
    setAlert("authAlert", err.message);
  } finally {
    setButtonLoading(btn, false);
  }
});

el("restartAuthBtn").addEventListener("click", () => {
  setAlert("authAlert", "");
  renderAuthForm({ ...state.auth, state: "disconnected" });
});

el("logoutBtn").addEventListener("click", async () => {
  const btn = el("logoutBtn");
  setButtonLoading(btn, true, "Signing out…");
  try {
    stopPlayer();
    const auth = await apiFetch("/api/auth/logout", { method: "POST" });
    state.auth = auth;
    state.library = null;
    state.hubState = null;
    renderAuthBar(auth);
    renderAuthForm(auth);
  } catch (err) {
    showToast(err.message);
  } finally {
    setButtonLoading(btn, false);
  }
});

// Setup picker filters & submit
el("setupChatSearch").addEventListener("input", (e) => {
  state.setupSearch = e.target.value;
  renderSourcePicker({
    gridId: "setupChatGrid",
    countId: "setupSelectedCount",
    searchText: state.setupSearch,
    filterType: state.setupFilterType,
    selectedSet: state.setupSelectedIds,
    submitBtnId: "completeSetupBtn",
  });
});

el("setupTypeFilters").addEventListener("click", (e) => {
  const btn = e.target.closest(".pill");
  if (!btn) return;
  for (const p of el("setupTypeFilters").querySelectorAll(".pill")) p.classList.remove("active");
  btn.classList.add("active");
  state.setupFilterType = btn.dataset.type || "";
  renderSourcePicker({
    gridId: "setupChatGrid",
    countId: "setupSelectedCount",
    searchText: state.setupSearch,
    filterType: state.setupFilterType,
    selectedSet: state.setupSelectedIds,
    submitBtnId: "completeSetupBtn",
  });
});

el("completeSetupBtn").addEventListener("click", async () => {
  setAlert("setupAlert", "");
  const btn = el("completeSetupBtn");
  setButtonLoading(btn, true, "Indexing selected channels…");
  try {
    const res = await apiFetch("/api/hub/setup", {
      method: "POST",
      body: JSON.stringify({ source_ids: Array.from(state.setupSelectedIds) }),
    });
    showToast(`TeleFlix ready! Indexed ${res.total_items} video(s).`);
    await loadHubLibrary();
  } catch (err) {
    setAlert("setupAlert", err.message);
  } finally {
    setButtonLoading(btn, false);
    btn.disabled = state.setupSelectedIds.size === 0;
  }
});

// Settings modal filters & save
el("settingsBtn").addEventListener("click", openSettingsModal);
el("emptyManageChannelsBtn").addEventListener("click", openSettingsModal);
el("closeSettingsBtn").addEventListener("click", () => el("settingsModal").classList.add("hidden"));
el("cancelSettingsBtn").addEventListener("click", () => el("settingsModal").classList.add("hidden"));

el("settingsChatSearch").addEventListener("input", (e) => {
  state.settingsSearch = e.target.value;
  renderSourcePicker({
    gridId: "settingsChatGrid",
    countId: "settingsSelectedCount",
    searchText: state.settingsSearch,
    filterType: state.settingsFilterType,
    selectedSet: state.settingsSelectedIds,
    submitBtnId: null,
  });
});

el("settingsTypeFilters").addEventListener("click", (e) => {
  const btn = e.target.closest(".pill");
  if (!btn) return;
  for (const p of el("settingsTypeFilters").querySelectorAll(".pill")) p.classList.remove("active");
  btn.classList.add("active");
  state.settingsFilterType = btn.dataset.type || "";
  renderSourcePicker({
    gridId: "settingsChatGrid",
    countId: "settingsSelectedCount",
    searchText: state.settingsSearch,
    filterType: state.settingsFilterType,
    selectedSet: state.settingsSelectedIds,
    submitBtnId: null,
  });
});

el("saveTmdbBtn").addEventListener("click", async () => {
  const btn = el("saveTmdbBtn");
  setButtonLoading(btn, true, "Applying…");
  try {
    const key = el("tmdbKeyInput").value.trim();
    const res = await apiFetch("/api/hub/settings", {
      method: "PUT",
      body: JSON.stringify({ tmdb_api_key: key || null }),
    });
    state.hubState = res;
    el("tmdbKeyInput").value = "";
    showToast(res.tmdb_configured ? "TMDB enrichment complete!" : "TMDB key cleared.");
    await loadHubLibrary();
  } catch (err) {
    setAlert("settingsAlert", err.message);
  } finally {
    setButtonLoading(btn, false);
  }
});

el("saveSettingsBtn").addEventListener("click", async () => {
  setAlert("settingsAlert", "");
  const btn = el("saveSettingsBtn");
  setButtonLoading(btn, true, "Updating library…");
  try {
    const res = await apiFetch("/api/hub/sources", {
      method: "PUT",
      body: JSON.stringify({ source_ids: Array.from(state.settingsSelectedIds) }),
    });
    el("settingsModal").classList.add("hidden");
    showToast(`Sources updated (${res.total_items} video(s) in library)`);
    await loadHubLibrary();
  } catch (err) {
    setAlert("settingsAlert", err.message);
  } finally {
    setButtonLoading(btn, false);
  }
});

async function runSync(loadOlder = false, btn = el("syncBtn")) {
  setButtonLoading(btn, true, loadOlder ? "Scanning…" : "Syncing…");
  try {
    const res = await apiFetch(`/api/hub/sync?load_older=${loadOlder}`, { method: "POST" });
    showToast(`Synced ${res.synced_sources} source(s): ${res.new_items_indexed} new item(s)`);
    await loadHubLibrary();
  } catch (err) {
    showToast(err.message);
  } finally {
    setButtonLoading(btn, false);
  }
}

el("syncBtn").addEventListener("click", () => runSync(false, el("syncBtn")));
el("scanOlderBtn").addEventListener("click", () => runSync(true, el("scanOlderBtn")));
el("settingsScanOlderBtn").addEventListener("click", async () => {
  el("settingsModal").classList.add("hidden");
  await runSync(true, el("syncBtn"));
});

// Navbar filters & search
el("logoHome").addEventListener("click", () => {
  if (state.auth?.state !== "authorized") return;
  state.navMode = "home";
  state.filterChatId = "";
  state.searchQuery = "";
  state.selectedHeroKey = null;
  el("hubSearchInput").value = "";
  for (const b of el("hubNavLinks").querySelectorAll(".nav-link")) {
    b.classList.toggle("active", b.dataset.nav === "home");
  }
  loadHubLibrary();
});

el("hubNavLinks").addEventListener("click", (e) => {
  const btn = e.target.closest(".nav-link");
  if (!btn) return;
  state.navMode = btn.dataset.nav;
  for (const b of el("hubNavLinks").querySelectorAll(".nav-link")) b.classList.remove("active");
  btn.classList.add("active");
  loadHubLibrary();
});

el("sourceFilterSelect").addEventListener("change", (e) => {
  state.filterChatId = e.target.value;
  loadHubLibrary();
});

el("hubSearchInput").addEventListener("input", (e) => {
  state.searchQuery = e.target.value;
  clearTimeout(loadHubLibrary._timer);
  loadHubLibrary._timer = setTimeout(loadHubLibrary, 220);
});

el("clearFiltersBtn").addEventListener("click", () => {
  state.navMode = "home";
  state.filterChatId = "";
  state.searchQuery = "";
  el("hubSearchInput").value = "";
  el("sourceFilterSelect").value = "";
  for (const b of el("hubNavLinks").querySelectorAll(".nav-link")) {
    b.classList.toggle("active", b.dataset.nav === "home");
  }
  loadHubLibrary();
});

// Modal close & playback progress tracking
async function closeDetailModal() {
  if (document.fullscreenElement) {
    await document.exitFullscreen().catch(() => {});
  }
  const wrap = el("modalPlayerWrap");
  if (wrap.classList.contains("app-fullscreen") && window.webkit?.messageHandlers?.teleFlix) {
    window.webkit.messageHandlers.teleFlix.postMessage({ action: "exitFullscreen" });
    wrap.classList.remove("app-fullscreen");
  }
  const video = el("videoPlayer");
  if (state.activeItem && video.currentTime > 1) {
    await persistProgress(state.activeItem, video.currentTime, video.duration);
    loadHubLibrary();
  }
  stopPlayer();
  el("detailModal").classList.add("hidden");
}

window.addEventListener("pagehide", () => {
  const video = el("videoPlayer");
  if (state.activeItem && video && video.currentTime > 1) {
    persistProgress(state.activeItem, video.currentTime, video.duration);
  }
});

window.__onNativeFullscreenChange = (isFullscreen) => {
  const wrap = el("modalPlayerWrap");
  if (!isFullscreen) {
    wrap.classList.remove("app-fullscreen");
  } else if (!wrap.classList.contains("hidden")) {
    wrap.classList.add("app-fullscreen");
  }
  updateFullscreenLabel();
};

el("fullscreenBtn").addEventListener("click", async () => {
  const wrap = el("modalPlayerWrap");
  const video = el("videoPlayer");

  // Native TeleFlix.app bridge
  if (window.webkit?.messageHandlers?.teleFlix) {
    const nextFs = !wrap.classList.contains("app-fullscreen");
    wrap.classList.toggle("app-fullscreen", nextFs);
    window.webkit.messageHandlers.teleFlix.postMessage({ action: "toggleFullscreen" });
    updateFullscreenLabel();
    return;
  }

  if (document.fullscreenElement || document.webkitFullscreenElement) {
    if (document.exitFullscreen) await document.exitFullscreen().catch(() => {});
    else if (document.webkitExitFullscreen) document.webkitExitFullscreen();
    return;
  }
  if (wrap.requestFullscreen) {
    wrap.requestFullscreen().catch(() => {
      if (video.webkitEnterFullscreen) video.webkitEnterFullscreen();
    });
  } else if (wrap.webkitRequestFullscreen) {
    wrap.webkitRequestFullscreen();
  } else if (video.webkitEnterFullscreen) {
    video.webkitEnterFullscreen();
  }
});

function updateFullscreenLabel() {
  const wrap = el("modalPlayerWrap");
  const active = Boolean(
    document.fullscreenElement ||
      document.webkitFullscreenElement ||
      wrap.classList.contains("app-fullscreen")
  );
  el("fullscreenBtn").textContent = active ? "✕ Exit Fullscreen" : "⛶ Fullscreen";
}

document.addEventListener("fullscreenchange", updateFullscreenLabel);
document.addEventListener("webkitfullscreenchange", updateFullscreenLabel);

el("closeDetailBtn").addEventListener("click", closeDetailModal);
el("detailModal").addEventListener("click", (e) => {
  if (e.target === el("detailModal")) closeDetailModal();
});
el("settingsModal").addEventListener("click", (e) => {
  if (e.target === el("settingsModal")) el("settingsModal").classList.add("hidden");
});

/* ---------- Telegram Bot Search & Auto-Save ---------- */

function populateBotSelects(bots, sources, cfg) {
  const sel = el("botModalPickerSelect");
  sel.innerHTML = `<option value="">-- Select a Telegram bot --</option>`;
  for (const b of bots) {
    const opt = document.createElement("option");
    const val = b.username ? `@${b.username}` : String(b.id);
    opt.value = val;
    opt.textContent = b.username ? `${b.title} (@${b.username})` : `${b.title} (${b.kind})`;
    sel.appendChild(opt);
  }
  if (cfg?.bot_peer) {
    sel.value = cfg.bot_peer;
  }

  el("botModalPeerInput").value = cfg?.bot_peer || "";

  const targetSel = el("botModalTargetSelect");
  targetSel.innerHTML = "";
  if (!sources.length) {
    const emptyOpt = document.createElement("option");
    emptyOpt.value = "";
    emptyOpt.textContent = "No channels configured yet";
    targetSel.appendChild(emptyOpt);
  } else {
    for (const s of sources) {
      const opt = document.createElement("option");
      opt.value = String(s.chat_id);
      opt.textContent = s.title;
      targetSel.appendChild(opt);
    }
    if (cfg?.target_chat_id) {
      targetSel.value = String(cfg.target_chat_id);
    }
  }
}

async function loadBotSetupUI(forceRefreshBots = false) {
  const [bots, cfg] = await Promise.all([
    !state.botList || forceRefreshBots ? apiFetch("/api/hub/bots") : Promise.resolve(state.botList),
    apiFetch("/api/hub/bot-config"),
  ]);
  state.botList = bots;
  state.botConfig = cfg;
  const sources = state.library?.sources || state.hubState?.sources || [];
  populateBotSelects(bots, sources, cfg);
}

el("botModalPickerSelect").addEventListener("change", () => {
  if (el("botModalPickerSelect").value) {
    el("botModalPeerInput").value = el("botModalPickerSelect").value;
  }
});

function renderBotActionResult(res) {
  const area = el("botResultsArea");
  const replyBox = el("botReplyText");
  const buttonsGrid = el("botButtonsGrid");
  const savedList = el("botSavedList");

  area.classList.remove("hidden");
  buttonsGrid.innerHTML = "";
  savedList.innerHTML = "";
  savedList.classList.add("hidden");

  if (res.callback_notice) {
    showToast(res.callback_notice);
  }

  if (res.status === "saved" && Array.isArray(res.saved_items) && res.saved_items.length > 0) {
    replyBox.classList.add("hidden");
    savedList.classList.remove("hidden");
    const targetLabel = res.target_chat_title || "your channel";

    for (const item of res.saved_items) {
      const card = document.createElement("div");
      card.className = "bot-saved-card";
      const info = document.createElement("div");
      const titleEl = document.createElement("strong");
      titleEl.textContent = item.clean_title || item.file_name;
      const metaEl = document.createElement("div");
      metaEl.className = "muted small";
      metaEl.textContent = `Saved to ${targetLabel} • ${formatBytes(item.file_size)}`;
      info.append(titleEl, metaEl);

      const playNowBtn = document.createElement("button");
      playNowBtn.type = "button";
      playNowBtn.className = "btn btn-play btn-sm";
      playNowBtn.textContent = "▶ Play Now";
      playNowBtn.onclick = () => {
        el("botSearchModal").classList.add("hidden");
        openDetailModal(item, true, false);
      };

      card.append(info, playNowBtn);
      savedList.appendChild(card);
    }
    showToast(`Added ${res.saved_items.length} movie(s) to ${targetLabel}!`);
    loadHubLibrary().catch(() => {});
    return;
  }

  if (res.message) {
    replyBox.textContent = res.message.text || "";
    replyBox.classList.toggle("hidden", !res.message.text);

    for (const opt of res.message.buttons || []) {
      if (opt.kind === "url" && opt.url) {
        const link = document.createElement("a");
        link.className = "btn btn-secondary bot-option-btn";
        link.href = opt.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = `${opt.text} ↗`;
        buttonsGrid.appendChild(link);
        continue;
      }

      const optBtn = document.createElement("button");
      optBtn.type = "button";
      optBtn.className = "btn btn-secondary bot-option-btn";
      optBtn.textContent = opt.text;
      optBtn.onclick = async () => {
        setAlert("botSearchAlert", "");
        setButtonLoading(optBtn, true, "Waiting for bot…");
        try {
          const isAdmin = isAdminProfile();
          const rawTarget = isAdmin ? el("botModalTargetSelect").value : "";
          const targetId = rawTarget ? Number(rawTarget) : null;
          const nextRes = await apiFetch("/api/hub/bot-click", {
            method: "POST",
            body: JSON.stringify({
              chat_id: res.message.chat_id,
              message_id: res.message.message_id,
              row: opt.row,
              col: opt.col,
              kind: opt.kind,
              url: opt.url,
              command: opt.command,
              target_chat_id: targetId,
            }),
          });
          renderBotActionResult(nextRes);
        } catch (err) {
          setAlert("botSearchAlert", err.message);
        } finally {
          setButtonLoading(optBtn, false);
        }
      };
      buttonsGrid.appendChild(optBtn);
    }
    return;
  }

  replyBox.classList.add("hidden");
  setAlert("botSearchAlert", res.callback_notice || "Bot did not reply in time. Please try again.");
}

/* ---------- Profile Management (Admin Only) ---------- */

function renderProfilesManageList() {
  const list = el("profilesManageList");
  list.innerHTML = "";
  for (const p of state.profiles) {
    const row = document.createElement("div");
    row.className = "profile-manage-row";

    const info = document.createElement("div");
    info.className = "profile-manage-info";
    const av = document.createElement("span");
    av.className = "profile-pill-avatar";
    av.textContent = (p.name || "U").trim().charAt(0).toUpperCase() || "U";
    av.style.background = p.avatar_color || "#e50914";

    const textWrap = document.createElement("div");
    const nameStrong = document.createElement("strong");
    nameStrong.textContent = p.name;
    const sub = document.createElement("div");
    sub.className = "muted small";
    sub.textContent = `${p.is_admin ? "Admin" : "Viewer (Search + Watch only)"} • ${p.has_pin ? "🔒 PIN set" : "No PIN"}`;
    textWrap.append(nameStrong, sub);
    info.append(av, textWrap);

    const actions = document.createElement("div");
    actions.className = "row-actions";

    const pinInput = document.createElement("input");
    pinInput.type = "password";
    pinInput.inputMode = "numeric";
    pinInput.maxLength = 8;
    pinInput.placeholder = p.has_pin ? "New PIN" : "Set PIN";
    pinInput.className = "input";
    pinInput.style.width = "105px";
    pinInput.style.padding = "6px 8px";

    const savePinBtn = document.createElement("button");
    savePinBtn.type = "button";
    savePinBtn.className = "btn btn-secondary btn-sm";
    savePinBtn.textContent = "Save PIN";
    savePinBtn.onclick = async () => {
      setAlert("profilesModalAlert", "");
      const pinVal = pinInput.value.trim();
      if (!pinVal) {
        setAlert("profilesModalAlert", "Enter a 4–8 digit PIN first.");
        return;
      }
      setButtonLoading(savePinBtn, true, "Saving…");
      try {
        const updated = await apiFetch(`/api/profiles/${p.id}`, {
          method: "PUT",
          body: JSON.stringify({ pin: pinVal }),
        });
        if (state.activeProfile?.id === updated.id) {
          setActiveProfileSession(updated, null);
        }
        await refreshProfilesList();
        showToast(`PIN updated for ${updated.name}`);
      } catch (err) {
        setAlert("profilesModalAlert", err.message);
      } finally {
        setButtonLoading(savePinBtn, false);
      }
    };

    actions.append(pinInput, savePinBtn);

    if (p.has_pin) {
      const clearPinBtn = document.createElement("button");
      clearPinBtn.type = "button";
      clearPinBtn.className = "btn btn-ghost btn-sm";
      clearPinBtn.textContent = "Remove PIN";
      clearPinBtn.onclick = async () => {
        setAlert("profilesModalAlert", "");
        setButtonLoading(clearPinBtn, true, "Removing…");
        try {
          const updated = await apiFetch(`/api/profiles/${p.id}`, {
            method: "PUT",
            body: JSON.stringify({ clear_pin: true }),
          });
          if (state.activeProfile?.id === updated.id) {
            setActiveProfileSession(updated, null);
          }
          await refreshProfilesList();
          showToast(`PIN removed from ${updated.name}`);
        } catch (err) {
          setAlert("profilesModalAlert", err.message);
        } finally {
          setButtonLoading(clearPinBtn, false);
        }
      };
      actions.appendChild(clearPinBtn);
    }

    if (!p.is_admin) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-ghost btn-sm";
      delBtn.textContent = "Delete";
      delBtn.onclick = async () => {
        setAlert("profilesModalAlert", "");
        setButtonLoading(delBtn, true, "Deleting…");
        try {
          await apiFetch(`/api/profiles/${p.id}`, { method: "DELETE" });
          await refreshProfilesList();
          showToast(`Deleted profile "${p.name}"`);
        } catch (err) {
          setAlert("profilesModalAlert", err.message);
        } finally {
          setButtonLoading(delBtn, false);
        }
      };
      actions.appendChild(delBtn);
    }

    row.append(info, actions);
    list.appendChild(row);
  }
}

async function refreshProfilesList() {
  const res = await apiFetch("/api/profiles");
  state.profiles = res.profiles || [];
  if (res.active_profile) {
    setActiveProfileSession(res.active_profile, null);
  }
  renderProfilesManageList();
  if (!el("profileSection").classList.contains("hidden")) {
    renderProfilePicker();
  }
}

async function openProfilesModal() {
  setAlert("profilesModalAlert", "");
  el("profilesModal").classList.remove("hidden");
  await refreshProfilesList();
}

el("profileSwitchBtn").addEventListener("click", () => {
  openProfilePicker().catch((err) => showToast(err.message));
});

el("profilePinForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.pendingPinProfile) return;
  const btn = el("profilePinSubmitBtn");
  setButtonLoading(btn, true, "Unlocking…");
  try {
    await selectProfileById(
      state.pendingPinProfile.id,
      el("profilePinInput").value.trim(),
      state.pendingAfterPinAction
    );
  } catch (err) {
    setAlert("profilePickerAlert", err.message);
    el("profilePinInput").select();
  } finally {
    setButtonLoading(btn, false);
  }
});

el("profilePinCancelBtn").addEventListener("click", () => {
  state.pendingPinProfile = null;
  state.pendingAfterPinAction = null;
  el("profilePinForm").classList.add("hidden");
  el("profilePinInput").value = "";
  setAlert("profilePickerAlert", "");
});

el("openManageProfilesFromPickerBtn").addEventListener("click", async () => {
  setAlert("profilePickerAlert", "");
  if (isAdminProfile()) {
    await openProfilesModal();
    return;
  }
  const adminProfile = state.profiles.find((p) => p.is_admin);
  if (!adminProfile) return;
  if (adminProfile.has_pin) {
    showPinPromptForProfile(adminProfile, "manageProfiles");
    return;
  }
  try {
    await selectProfileById(adminProfile.id, null, "manageProfiles");
  } catch (err) {
    setAlert("profilePickerAlert", err.message);
  }
});

el("settingsManageProfilesBtn").addEventListener("click", async () => {
  el("settingsModal").classList.add("hidden");
  await openProfilesModal();
});

el("closeProfilesBtn").addEventListener("click", () => el("profilesModal").classList.add("hidden"));
el("profilesModal").addEventListener("click", (e) => {
  if (e.target === el("profilesModal")) el("profilesModal").classList.add("hidden");
});

el("newProfileColorPicker").addEventListener("click", (e) => {
  const sw = e.target.closest(".color-swatch");
  if (!sw) return;
  for (const s of el("newProfileColorPicker").querySelectorAll(".color-swatch")) s.classList.remove("active");
  sw.classList.add("active");
  state.newProfileColor = sw.dataset.color || "#e50914";
});

el("createProfileForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  setAlert("profilesModalAlert", "");
  const btn = el("createProfileSubmitBtn");
  const name = el("newProfileNameInput").value.trim();
  const pin = el("newProfilePinInput").value.trim() || null;
  if (!name) return;
  setButtonLoading(btn, true, "Adding…");
  try {
    await apiFetch("/api/profiles", {
      method: "POST",
      body: JSON.stringify({
        name,
        avatar_color: state.newProfileColor,
        pin,
      }),
    });
    el("newProfileNameInput").value = "";
    el("newProfilePinInput").value = "";
    await refreshProfilesList();
    showToast(`Profile "${name}" created`);
  } catch (err) {
    setAlert("profilesModalAlert", err.message);
  } finally {
    setButtonLoading(btn, false);
  }
});

el("botSearchOpenBtn").addEventListener("click", async () => {
  setAlert("botSearchAlert", "");
  el("botResultsArea").classList.add("hidden");
  el("botSearchModal").classList.remove("hidden");
  const isAdmin = isAdminProfile();
  el("botConfigBox").classList.toggle("hidden", !isAdmin);
  el("botModalSubtitle").textContent = isAdmin
    ? "Search a Telegram bot and click any movie option — TeleFlix forwards it straight into your chosen channel."
    : "Search for a movie and click any option to add it to the library.";
  if (isAdmin) {
    try {
      await loadBotSetupUI();
    } catch (err) {
      setAlert("botSearchAlert", err.message);
    }
  }
  el("botQueryInput").focus();
});

el("closeBotSearchBtn").addEventListener("click", () => el("botSearchModal").classList.add("hidden"));
el("botSearchModal").addEventListener("click", (e) => {
  if (e.target === el("botSearchModal")) el("botSearchModal").classList.add("hidden");
});

el("botSearchForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  setAlert("botSearchAlert", "");
  const btn = el("botSearchSubmitBtn");
  const query = el("botQueryInput").value.trim();
  const isAdmin = isAdminProfile();
  const botPeer = isAdmin ? (el("botModalPeerInput").value.trim() || null) : null;
  const rawTarget = isAdmin ? el("botModalTargetSelect").value : "";
  const targetId = rawTarget ? Number(rawTarget) : null;
  if (!query) return;

  setButtonLoading(btn, true, "Searching bot…");
  try {
    // Persist latest bot/target choice automatically for next time (Admin only)
    if (isAdmin && (botPeer || targetId)) {
      const savedCfg = await apiFetch("/api/hub/bot-config", {
        method: "PUT",
        body: JSON.stringify({ bot_peer: botPeer, target_chat_id: targetId }),
      });
      state.botConfig = savedCfg;
    }
    const res = await apiFetch("/api/hub/bot-search", {
      method: "POST",
      body: JSON.stringify(
        isAdmin ? { query, bot_peer: botPeer, target_chat_id: targetId } : { query }
      ),
    });
    renderBotActionResult(res);
  } catch (err) {
    setAlert("botSearchAlert", err.message);
  } finally {
    setButtonLoading(btn, false);
  }
});

el("videoPlayer").addEventListener("waiting", () => setPlayerLoading(true, "Buffering…"));
el("videoPlayer").addEventListener("seeking", () => setPlayerLoading(true, "Seeking…"));
el("videoPlayer").addEventListener("playing", () => {
  setPlayerLoading(false);
  applySubtitleSelection();
});
el("videoPlayer").addEventListener("canplay", () => {
  applyPendingSeek();
  setPlayerLoading(false);
});
el("videoPlayer").addEventListener("seeked", () => {
  setPlayerLoading(false);
  fetchAndSyncSubtitleCues();
});
el("videoPlayer").addEventListener("pause", () => {
  setPlayerLoading(false);
  const video = el("videoPlayer");
  if (state.activeItem && video.currentTime > 2) {
    persistProgress(state.activeItem, video.currentTime, video.duration).then(loadHubLibrary);
  }
});

el("videoPlayer").addEventListener("timeupdate", () => {
  const video = el("videoPlayer");
  const now = Date.now();
  if (state.activeItem && now - state.lastProgressSentAt > 4000 && video.currentTime > 2) {
    state.lastProgressSentAt = now;
    persistProgress(state.activeItem, video.currentTime, video.duration);
  }
});

el("audioTrackSelect").addEventListener("change", () => {
  if (!state.hlsPlayingItem || !state.hlsTracks) return;
  const video = el("videoPlayer");
  const resumePos = Number.isFinite(video.currentTime) ? video.currentTime : 0;
  const audioIdx = Number(el("audioTrackSelect").value) || 0;
  state.hlsAudioIdx = audioIdx;

  const item = state.hlsPlayingItem;
  saveTrackPreferences(item, { audio_idx: audioIdx });
  const tokenParam = new URL(fullStreamUrl(item.stream_url)).search;
  const qAmp = tokenParam ? tokenParam.replace("?", "&") : "";
  const url = fullStreamUrl(`/api/hls/${item.chat_id}/${item.message_id}/master.m3u8?audio=${audioIdx}${qAmp}`);
  el("hlsStatusText").textContent = "Switching audio track…";
  attachHlsStream(url, resumePos);
  applySubtitleSelection({ resetCues: true });
  el("hlsStatusText").textContent = "FFmpeg HLS active";
});

el("subtitleTrackSelect").addEventListener("change", () => {
  applySubtitleSelection({ resetCues: true });
  if (state.hlsPlayingItem) {
    const subIdx = Number(el("subtitleTrackSelect").value);
    saveTrackPreferences(state.hlsPlayingItem, { subtitle_idx: subIdx });
  }
});

el("videoPlayer").addEventListener("error", () => {
  setPlayerLoading(false);
  if (!state.activeItem) return;
  if (!state.hlsPlayingItem && !state.hlsTriedFallback) {
    state.hlsTriedFallback = true;
    showToast("Switching to FFmpeg HLS mode for audio/codec support…");
    startHlsPlayback(state.activeItem, 0);
    return;
  }
  const warning = el("playerWarning");
  warning.textContent = "Browser could not decode this video. Click 'Open in VLC' or copy the HTTP Stream URL for MX Player.";
  warning.classList.remove("hidden");
});

bootstrap().catch((err) => {
  showToast(`Startup error: ${err.message}`);
});
