// Local AI Manager: puente entre las órdenes rápidas de la app y el navegador.
//
// La app no habla con el navegador directamente: el navegador lanza el programa
// «com.localaimanager.browser» (native messaging, solo para esta extensión) y la app le
// manda órdenes por un socket de archivo que solo puede usar tu usuario.
//
// Solo hay órdenes fijas: listar, activar, abrir y cerrar pestañas, y en YouTube y
// YouTube Music volumen, me gusta, qué suena y buscar y poner. Nada de ejecutar código
// que llegue de fuera.

// Chromium usa chrome.* y Firefox browser.* (las dos con promesas): el mismo código vale
// para los dos.
const api = typeof browser !== "undefined" ? browser : chrome;
const HOST = "com.localaimanager.browser";
const SEARCH = {
  youtube_music: (q) => "https://music.youtube.com/search?q=" + encodeURIComponent(q),
  youtube: (q) => "https://www.youtube.com/results?search_query=" + encodeURIComponent(q),
};
const PLAYER_HOSTS = ["music.youtube.com", "www.youtube.com", "youtube.com", "m.youtube.com"];

let port = null;

function browserName() {
  if (typeof browser !== "undefined" || /Firefox\//.test(navigator.userAgent)) {
    for (const k of ["LibreWolf", "Waterfox"]) if (navigator.userAgent.includes(k)) return k;
    return "Firefox";
  }
  if (navigator.brave) return "Brave";
  const brands = (navigator.userAgentData && navigator.userAgentData.brands) || [];
  const known = ["Brave", "Google Chrome", "Microsoft Edge", "Vivaldi", "Opera", "Chromium"];
  for (const k of known) if (brands.some((b) => b.brand === k)) return k;
  return "Chromium";
}

function connect() {
  if (port) return;
  try {
    port = api.runtime.connectNative(HOST);
  } catch (e) {
    port = null;
    return;
  }
  port.onMessage.addListener(onMessage);
  port.onDisconnect.addListener(() => {
    void api.runtime.lastError;   // sin la app instalada: se reintenta con la alarma
    port = null;
  });
  port.postMessage({type: "hello", browser: browserName(),
                    version: api.runtime.getManifest().version});
}

api.runtime.onStartup.addListener(connect);
api.runtime.onInstalled.addListener(connect);
api.alarms.create("reconnect", {periodInMinutes: 1});
api.alarms.onAlarm.addListener(connect);
connect();

async function onMessage(msg) {
  if (!msg || msg.id === undefined) return;
  let res;
  try {
    const fn = HANDLERS[msg.cmd];
    res = fn ? await fn(msg.args || {}) : {error: "orden desconocida: " + msg.cmd};
  } catch (e) {
    res = {error: String((e && e.message) || e)};
  }
  if (port) port.postMessage(Object.assign({id: msg.id}, res));
}

// ------------------------------------------------------------------ pestañas
function tabInfo(t, focusedWindow) {
  return {id: t.id, windowId: t.windowId, title: t.title || "", url: t.url || "",
          active: !!t.active, audible: !!t.audible,
          muted: !!(t.mutedInfo && t.mutedInfo.muted),
          focused: t.windowId === focusedWindow};
}

async function focusTab(tab) {
  await api.tabs.update(tab.id, {active: true});
  await api.windows.update(tab.windowId, {focused: true});
}

function waitComplete(tabId, timeoutMs) {
  return new Promise((resolve) => {
    const done = (ok) => {
      clearTimeout(timer);
      api.tabs.onUpdated.removeListener(listener);
      resolve(ok);
    };
    const listener = (id, info) => {
      if (id === tabId && info.status === "complete") done(true);
    };
    const timer = setTimeout(() => done(false), timeoutMs);
    api.tabs.onUpdated.addListener(listener);
  });
}

function isWeb(url) {
  return typeof url === "string" && /^https?:\/\//.test(url);
}

function isPlayerTab(tab) {
  try {
    return PLAYER_HOSTS.includes(new URL(tab.url).hostname);
  } catch (e) {
    return false;
  }
}

async function getTab(tabId) {
  const tab = await api.tabs.get(Number(tabId));
  if (!isPlayerTab(tab)) throw new Error("esa pestaña no es de YouTube ni de YouTube Music");
  return tab;
}

async function runInPage(tabId, func, args) {
  const [r] = await api.scripting.executeScript({target: {tabId: tabId}, world: "MAIN",
                                                    func: func, args: args || []});
  return (r && r.result) || {error: "la página no ha respondido"};
}

const HANDLERS = {
  hello: async () => ({browser: browserName(), version: api.runtime.getManifest().version}),

  // la app ha copiado una versión nueva de la extensión: volver a cargarla desde el disco
  reload: async () => {
    setTimeout(() => api.runtime.reload(), 300);
    return {done: true};
  },

  tabs: async () => {
    const win = await api.windows.getLastFocused().catch(() => null);
    const tabs = await api.tabs.query({});
    return {tabs: tabs.map((t) => tabInfo(t, win && win.id))};
  },

  focus: async ({tabId}) => {
    const tab = await api.tabs.get(Number(tabId));
    await focusTab(tab);
    return {done: true, title: tab.title};
  },

  close: async ({tabId}) => {
    const tab = await api.tabs.get(Number(tabId));
    await api.tabs.remove(tab.id);
    return {done: true, title: tab.title};
  },

  open: async ({url, tabId}) => {
    if (!isWeb(url)) return {error: "solo direcciones web"};
    const tab = tabId ? await api.tabs.update(Number(tabId), {url: url, active: true})
                      : await api.tabs.create({url: url, active: true});
    await api.windows.update(tab.windowId, {focused: true});
    return {done: true, tabId: tab.id};
  },

  player: async ({tabId, action, value}) => {
    const tab = await getTab(tabId);
    const r = await runInPage(tab.id, pagePlayer, [String(action), value === undefined ? null : value]);
    return Object.assign({tabTitle: tab.title}, r);
  },

  now_playing: async ({tabId}) => {
    const tab = await api.tabs.get(Number(tabId));
    if (!isPlayerTab(tab)) return {title: tab.title || ""};
    return await runInPage(tab.id, pageNowPlaying, []);
  },

  search_play: async ({tabId, site, query, play}) => {
    if (!SEARCH[site] || !query) return {error: "búsqueda no válida"};
    const url = SEARCH[site](String(query));
    let tab = tabId ? await api.tabs.update(Number(tabId), {url: url, active: true})
                    : await api.tabs.create({url: url, active: true});
    await api.windows.update(tab.windowId, {focused: true});
    if (!play) return {done: true};
    await waitComplete(tab.id, 15000);
    const r = await runInPage(tab.id, pagePlayFirst, [site]);
    if (r.error) return r;
    // si el navegador no deja empezar solo (reproducción automática), un empujón
    await new Promise((ok) => setTimeout(ok, 3500));
    const s = await runInPage(tab.id, pageEnsurePlaying, []).catch(() => ({}));
    return Object.assign(r, {paused: s.paused === true});
  },
};

// ------------------------------------------------------------------ dentro de la página
// Estas funciones se ejecutan en la página (YouTube / YouTube Music), así que no pueden
// usar nada de fuera: todo lo que necesitan va dentro.

async function pagePlayer(action, value) {
  const ytm = location.hostname === "music.youtube.com";
  const p = document.getElementById("movie_player");
  const api = p && typeof p.getVolume === "function" ? p : null;
  const video = document.querySelector("video");
  const text = (el) => ((el && el.textContent) || "").trim().replace(/\s+/g, " ");
  const getTitle = () => {
    const md = navigator.mediaSession && navigator.mediaSession.metadata;
    return (md && md.title) || text(document.querySelector("ytmusic-player-bar .title")) ||
      text(document.querySelector("ytd-watch-metadata h1")) || document.title;
  };
  const title = getTitle();

  if (["like", "dislike", "unlike"].includes(action)) {
    const label = (b) => ((b && (b.getAttribute("aria-label") || b.getAttribute("title"))) || "")
      .toLowerCase();
    const isDislike = (t) => /dislike|no me gusta/.test(t);
    const isLike = (t) => !isDislike(t) && /like|me gusta/.test(t);
    let likeBtn = null, dislikeBtn = null, status = null;
    if (ytm) {
      const r = document.querySelector("ytmusic-player-bar ytmusic-like-button-renderer") ||
                document.querySelector("ytmusic-like-button-renderer");
      if (r) {
        status = r.getAttribute("like-status");          // LIKE | DISLIKE | INDIFFERENT
        const bs = Array.from(r.querySelectorAll("button, tp-yt-paper-icon-button"));
        likeBtn = r.querySelector("#button-shape-like button") || bs.find((b) => isLike(label(b)));
        dislikeBtn = r.querySelector("#button-shape-dislike button") ||
                     bs.find((b) => isDislike(label(b)));
      }
    } else {
      likeBtn = document.querySelector("ytd-watch-metadata like-button-view-model button");
      dislikeBtn = document.querySelector("ytd-watch-metadata dislike-button-view-model button");
      if (!likeBtn) {
        const bs = Array.from(document.querySelectorAll(
          "ytd-watch-metadata button[aria-pressed], #actions button[aria-pressed]"));
        likeBtn = bs.find((b) => isLike(label(b)));
        dislikeBtn = dislikeBtn || bs.find((b) => isDislike(label(b)));
      }
    }
    const pressed = (b) => !!b && b.getAttribute("aria-pressed") === "true";
    const liked = status ? status === "LIKE" : pressed(likeBtn);
    const disliked = status ? status === "DISLIKE" : pressed(dislikeBtn);
    if (action === "dislike") {
      if (!dislikeBtn) return {error: "no encuentro el botón de no me gusta", title};
      if (disliked) return {already: true, title};
      dislikeBtn.click();
      return {done: true, title};
    }
    if (!likeBtn) return {error: "no encuentro el botón de me gusta", title};
    if ((action === "like") === liked) return {already: true, title};
    likeBtn.click();
    return {done: true, title};
  }

  if (!api && !video) return {error: "no hay ningún vídeo ni canción en esta pestaña"};

  if (["play", "pause", "toggle", "next", "previous", "restart"].includes(action)) {
    const isPlaying = () => (api && typeof api.getPlayerState === "function")
      ? api.getPlayerState() === 1 : !!video && !video.paused;
    const play = () => {
      if (api && typeof api.playVideo === "function") api.playVideo();
      else video.play().catch(() => {});
    };
    const pause = () => {
      if (api && typeof api.pauseVideo === "function") api.pauseVideo();
      else video.pause();
    };
    const clickBar = (sel) => {                 // YouTube Music: botones de la barra
      const b = ytm && document.querySelector("ytmusic-player-bar " + sel);
      if (b) b.click();
      return !!b;
    };
    if (action === "play") play();
    else if (action === "pause") pause();
    else if (action === "toggle") { if (isPlaying()) pause(); else play(); }
    else if (action === "next") {
      if (!clickBar(".next-button") && api && api.nextVideo) api.nextVideo();
    } else if (action === "previous") {
      if (!clickBar(".previous-button") && api && api.previousVideo) api.previousVideo();
    } else if (action === "restart") {
      if (api && api.seekTo) api.seekTo(0, true); else video.currentTime = 0;
      play();
    }
    await new Promise((ok) => setTimeout(ok, 700));
    return {playing: isPlaying(), title: getTitle()};
  }
  const getVol = () => (api ? api.getVolume() : Math.round(video.volume * 100));
  const isMuted = () => (api ? api.isMuted() : video.muted);
  const syncSlider = (n) => {               // YouTube Music: la barra de volumen de la interfaz
    const s = ytm && document.querySelector("ytmusic-player-bar #volume-slider");
    if (!s) return;
    try {
      s.value = n;
      s.dispatchEvent(new CustomEvent("change", {bubbles: true}));
    } catch (e) { /* solo es la barra */ }
  };
  const setVol = (n) => {
    n = Math.max(0, Math.min(100, Math.round(n)));
    if (api) {
      api.setVolume(n);
      if (n > 0 && api.isMuted()) api.unMute();
    } else {
      video.volume = n / 100;
      if (n > 0) video.muted = false;
    }
    syncSlider(n);
    return n;
  };
  const step = Number(value) || 10;
  switch (action) {
    case "volume_up": return {volume: setVol(getVol() + step), title};
    case "volume_down": return {volume: setVol(getVol() - step), title};
    case "volume_set": return {volume: setVol(Number(value)), title};
    case "mute":
      if (api) api.mute(); else video.muted = true;
      return {muted: true, volume: getVol(), title};
    case "unmute":
      if (api) api.unMute(); else video.muted = false;
      return {muted: false, volume: getVol(), title};
    case "status":
      return {volume: getVol(), muted: isMuted(), paused: video ? video.paused : null, title};
  }
  return {error: "acción desconocida: " + action};
}

function pageNowPlaying() {
  const text = (el) => ((el && el.textContent) || "").trim().replace(/\s+/g, " ");
  const md = navigator.mediaSession && navigator.mediaSession.metadata;
  const video = document.querySelector("video");
  return {
    title: (md && md.title) || text(document.querySelector("ytmusic-player-bar .title")) ||
           text(document.querySelector("ytd-watch-metadata h1")) || document.title,
    artist: (md && md.artist) || "",
    album: (md && md.album) || "",
    paused: video ? video.paused : null,
  };
}

async function pagePlayFirst(site) {
  const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
  const text = (el) => ((el && el.textContent) || "").trim().replace(/\s+/g, " ");
  for (let i = 0; i < 48; i++) {
    if (site === "youtube_music") {
      const target = document.querySelector("ytmusic-card-shelf-renderer") ||
        document.querySelector("ytmusic-shelf-renderer ytmusic-responsive-list-item-renderer");
      if (target) {
        const title = text(target.querySelector(".title"));
        const btn = target.querySelector("ytmusic-play-button-renderer");
        if (btn) {
          btn.click();
          return {done: true, title};
        }
        const a = target.querySelector('a[href*="watch?v="]');
        if (a) {
          a.click();
          return {done: true, title};
        }
      }
    } else {
      const a = document.querySelector("ytd-search ytd-video-renderer a#video-title") ||
                document.querySelector("ytd-video-renderer a#video-title");
      if (a) {
        const title = a.getAttribute("title") || text(a);
        a.click();
        return {done: true, title};
      }
    }
    await sleep(250);
  }
  return {error: "no he encontrado resultados"};
}

function pageEnsurePlaying() {
  const p = document.getElementById("movie_player");
  const video = document.querySelector("video");
  if (video && video.paused && p && typeof p.playVideo === "function") p.playVideo();
  return {paused: video ? video.paused : null};
}
