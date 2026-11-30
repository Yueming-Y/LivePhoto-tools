"use strict";

const byId = (id) => document.getElementById(id);
const file = byId("file");
const status = byId("status");
const still = byId("still");
const video = byId("motion");
const save = byId("save");
const platform = byId("platform");
const platformKey = "live-photo-platform";
const effect = byId("effect");
const level = byId("level");
const sample = byId("sample");
const positionTarget = byId("pick-position");
const moveEffect = byId("move-effect");
const retryEffect = byId("retry-effect");
const nextPhoto = byId("next-photo");
const photoList = byId("photo-list");
const saveBatch = byId("save-batch");
const downloadAndroidBatch = byId("download-android-batch");
const batchShortcutField = byId("batch-shortcut-name");
const defaultBatchShortcut = batchShortcutField.value;
const batchShortcutKey = "live-photo-batch-shortcut-name";
const localPrompts = {
  steam: "点一下图里的杯口或食物表面，蒸汽会从那里往上飘。",
  water: "点一下想让它泛起波纹的水面。",
};
const copyVideo = byId("copy-video");
const videoAddress = byId("video-address");
const shortcutNameField = byId("shortcut-name");
const shortcutCheck = byId("check-shortcut");
const shortcutNameKey = "live-photo-shortcut-name";
const defaultShortcutName = shortcutNameField.value;
let resultUrl;
platform.value = /Android/i.test(navigator.userAgent) ? "android" : "iphone";
try {
  shortcutNameField.value = localStorage.getItem(shortcutNameKey) || defaultShortcutName;
  batchShortcutField.value = localStorage.getItem(batchShortcutKey) || defaultBatchShortcut;
  const preferredPlatform = localStorage.getItem(platformKey);
  if (preferredPlatform === "iphone" || preferredPlatform === "android") platform.value = preferredPlatform;
} catch {
  // The name can still be entered for this page when browser storage is unavailable.
}
const isDesktop = location.pathname === "/";
let sessionPath = location.pathname;
let items = [];
let active = 0;
let batchId;
let batchJob;
let batchRequest = 0;
let batchLaunching = false;
let androidBatchDownloading = false;
let busy = false;
let previewSource;
let previewUrl;
const callback = new URLSearchParams(location.search);

function updateStatus(message, isError = false) {
  status.textContent = message;
  status.classList.toggle("error", isError);
}

function androidSelected() {
  return platform.value === "android";
}

function updatePlatform() {
  const android = androidSelected();
  byId("iphone-downloads").hidden = android;
  byId("iphone-setup").hidden = android;
  byId("android-setup").hidden = !android;
  byId("platform-hint").textContent = android ? "下载安卓相册可识别的动态照片。" :
    "用 iPhone 的 Safari 打开此页，保存实况照片。";
}

platform.addEventListener("change", () => {
  try {
    localStorage.setItem(platformKey, platform.value);
  } catch {
    // The format selection still works in this tab.
  }
  batchLaunching = false;
  updatePlatform();
  renderCurrent();
  prepareBatchSave();
});
updatePlatform();

function clearMotion() {
  save.hidden = true;
  save.removeAttribute("href");
  positionTarget.hidden = true;
  moveEffect.hidden = true;
  retryEffect.hidden = true;
  copyVideo.hidden = true;
  videoAddress.hidden = true;
  videoAddress.value = "";
  resultUrl = undefined;
  video.pause();
  video.removeAttribute("src");
  video.load();
  video.hidden = true;
  still.hidden = !previewUrl;
  byId("empty").hidden = Boolean(previewUrl);
}

function setPhotoView(item) {
  const source = item.file;
  if (source !== previewSource) {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewSource = source;
    previewUrl = source ? URL.createObjectURL(source) : undefined;
    if (previewUrl) {
      still.src = previewUrl;
      video.poster = previewUrl;
    } else {
      still.removeAttribute("src");
      video.removeAttribute("poster");
    }
  }
  byId("file-name").textContent = item.name;
  byId("pick-label").textContent = "更换照片";
}

function setControlsBusy(working) {
  busy = working;
  file.disabled = working;
  sample.disabled = working;
  effect.disabled = working;
  level.disabled = working || effect.value === "still";
  platform.disabled = working;
  if (working) {
    saveBatch.hidden = true;
    downloadAndroidBatch.hidden = true;
  }
}

function renderQueue() {
  byId("batch").hidden = items.length < 2;
  if (items.length < 2) return;
  renderQueueStatus();
  const rows = items.map((item, index) => {
    const row = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.disabled = busy;
    button.setAttribute("aria-pressed", String(index === active));
    const name = document.createElement("span");
    name.className = "photo-name";
    name.textContent = item.name;
    const state = document.createElement("span");
    state.className = "photo-state";
    state.textContent = photoState(item);
    button.append(name, state);
    button.addEventListener("click", () => {
      active = index;
      renderCurrent();
      rememberBatch();
      photoList.children[index]?.firstElementChild?.focus();
    });
    row.append(button);
    return row;
  });
  photoList.replaceChildren(...rows);
}

function renderQueueStatus() {
  const ready = items.filter((item) => item.path).length;
  const saved = androidSelected() ? 0 : items.filter((item) => item.saved).length;
  byId("batch-status").textContent = `共 ${items.length} 张，已生成 ${ready} 张${saved ? `，已保存 ${saved} 张` : ""}`;
}

function photoState(item) {
  if (item.saved && !androidSelected()) return "已保存";
  if (item.path) return androidSelected() ? "可下载" : "可保存";
  if (item.error) return "生成失败";
  return Object.hasOwn(localPrompts, item.effect) && !item.point ? "待选位置" : "待生成";
}

function updateShortcutLinks() {
  const name = shortcutNameField.value.trim() || defaultShortcutName;
  shortcutCheck.href = `shortcuts://open-shortcut?${new URLSearchParams({ name })}`;
  if (!resultUrl) return;
  if (androidSelected()) {
    save.href = androidDownloadPath(videoKey(items[active]));
    save.textContent = "下载安卓动态照片";
    return;
  }
  save.textContent = "保存为实况照片";
  const callbackPage = new URL(location.pathname, location.origin);
  callbackPage.searchParams.set("batch", batchId);
  callbackPage.searchParams.set("photo", String(active));
  const params = new URLSearchParams({ name, input: "text", text: resultUrl });
  for (const outcome of ["success", "error", "cancel"]) {
    callbackPage.searchParams.set("shortcut", outcome);
    params.set(`x-${outcome}`, callbackPage.href);
  }
  save.href = `shortcuts://x-callback-url/run-shortcut?${params}`;
}

function videoKey(item) {
  return item.path?.split("/").at(-1)?.replace(/\.mp4$/, "");
}

function androidDownloadPath(key) {
  return `${sessionPath}/android/${key}_MP.jpg`;
}

function setBatchLink(job) {
  saveBatch.classList.toggle("primary", !androidSelected());
  if (androidSelected()) {
    downloadAndroidBatch.textContent = `直接下载全部（${job.videos.length} 张）`;
    downloadAndroidBatch.disabled = androidBatchDownloading;
    downloadAndroidBatch.hidden = false;
    saveBatch.href = `${sessionPath}/batch/${job.key}/motion-photos.zip`;
    saveBatch.textContent = "打包下载 ZIP";
    saveBatch.hidden = false;
    saveBatch.setAttribute("aria-disabled", "false");
    return;
  }
  const name = batchShortcutField.value.trim() || defaultBatchShortcut;
  const manifest = new URL(`${sessionPath}/batch/${job.key}/manifest.txt`, location.origin);
  const callbackPage = new URL(location.pathname, location.origin);
  callbackPage.searchParams.set("batch", batchId);
  callbackPage.searchParams.set("job", job.key);
  const params = new URLSearchParams({ name, input: "text", text: manifest.href });
  for (const outcome of ["success", "error", "cancel"]) {
    callbackPage.searchParams.set("bulk", outcome);
    params.set(`x-${outcome}`, callbackPage.href);
  }
  saveBatch.href = `shortcuts://x-callback-url/run-shortcut?${params}`;
  saveBatch.textContent = `保存全部实况（${job.videos.length} 张）`;
  saveBatch.hidden = false;
  saveBatch.setAttribute("aria-disabled", String(batchLaunching));
}

async function prepareBatchSave() {
  const request = ++batchRequest;
  saveBatch.hidden = true;
  downloadAndroidBatch.hidden = true;
  const android = androidSelected();
  const videos = items.filter((item) => item.path && (android || !item.saved)).map(videoKey);
  if (busy || items.length < 2 || !videos.length) return;
  if (batchJob?.platform === platform.value && videos.join(",") === batchJob.videos.join(",")) {
    setBatchLink(batchJob);
    return;
  }
  try {
    const response = await fetch(`${sessionPath}/batch`, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({videos}),
    });
    const result = await response.json();
    if (request !== batchRequest || busy) return;
    if (!response.ok) throw new Error(result.error);
    const ready = new Set(result.ready);
    for (const item of items) {
      if (item.path && (android || !item.saved) && !ready.has(videoKey(item))) {
        item.path = undefined;
        item.error = "这段短片已过期，请重新生成。";
      }
    }
    batchJob = { key: result.key, videos: result.ready, platform: platform.value };
    renderQueue();
    setBatchLink(batchJob);
    rememberBatch();
  } catch (error) {
    if (request === batchRequest && !busy) {
      updateStatus(error.message || "无法准备批量保存，请重试。", true);
    }
  }
}

async function syncBatchStatus(job) {
  const response = await fetch(`${sessionPath}/batch/${encodeURIComponent(job.key)}`);
  if (!response.ok) {
    if (response.status === 404) batchJob = undefined;
    return null;
  }
  const result = await response.json();
  const saved = new Set(result.saved);
  const missing = new Set(result.missing);
  for (const item of items) {
    const id = videoKey(item);
    if (saved.has(id)) item.saved = true;
    if (missing.has(id)) {
      item.path = undefined;
      item.error = "这段短片已过期，请重新生成。";
    }
  }
  batchJob.videos = result.ready;
  rememberBatch();
  return result;
}

batchShortcutField.addEventListener("input", () => {
  try {
    localStorage.setItem(batchShortcutKey, batchShortcutField.value.trim());
  } catch {
    // The input still works for the current page.
  }
  if (batchJob && !saveBatch.hidden) setBatchLink(batchJob);
});

saveBatch.addEventListener("click", (event) => {
  if (androidSelected()) {
    updateStatus("正在打包动态照片。下载后请先解压 ZIP，再在相册里打开照片。");
    return;
  }
  if (batchLaunching || !batchJob) {
    event.preventDefault();
    return;
  }
  batchLaunching = true;
  saveBatch.setAttribute("aria-disabled", "true");
  rememberBatch();
  updateStatus("正在打开批量快捷指令，请留在快捷指令里等这一批保存完成。");
  setTimeout(() => {
    if (!document.hidden && batchLaunching) {
      batchLaunching = false;
      saveBatch.setAttribute("aria-disabled", "false");
    }
  }, 3000);
});

downloadAndroidBatch.addEventListener("click", async () => {
  const job = batchJob;
  if (!androidSelected() || !job?.videos.length || androidBatchDownloading) return;
  androidBatchDownloading = true;
  downloadAndroidBatch.disabled = true;
  try {
    for (const [index, key] of job.videos.entries()) {
      if (!androidSelected() || batchJob !== job || busy) return;
      const link = document.createElement("a");
      link.href = androidDownloadPath(key);
      link.download = `LIVE_${key}_MP.jpg`;
      link.hidden = true;
      document.body.append(link);
      try {
        link.click();
      } finally {
        link.remove();
      }
      updateStatus(`已请求下载 ${index + 1}/${job.videos.length} 张。如果浏览器询问是否允许多个文件下载，请点「允许」。`);
      if (index + 1 < job.videos.length) {
        // Space out the requests so the LAN server can generate each JPEG.
        await new Promise((resolve) => setTimeout(resolve, 450));
      }
    }
    updateStatus(`已向浏览器请求下载 ${job.videos.length} 张动态照片。可在浏览器的「下载」里查看。`);
  } finally {
    androidBatchDownloading = false;
    downloadAndroidBatch.disabled = false;
  }
});

shortcutNameField.addEventListener("input", () => {
  try {
    localStorage.setItem(shortcutNameKey, shortcutNameField.value.trim());
  } catch {
    // The visible field is enough to update the links for this page.
  }
  updateShortcutLinks();
});
updateShortcutLinks();

async function showResult(item) {
  const url = new URL(item.path, location.origin).href;
  resultUrl = url;
  updateStatus("正在检查短片是否可以保存…");
  let message;
  try {
    const response = await fetch(url, { method: "HEAD", cache: "no-store" });
    if (response.status === 404) {
      message = "这段短片已失效。请点「重新生成」，或重新选图。";
    } else if (!response.ok || !response.headers.get("Content-Type")?.startsWith("video/mp4")) {
      message = "电脑没有返回可保存的视频。请重新生成短片。";
    }
  } catch {
    message = "连不上电脑，暂时无法保存。请确认手机和电脑在同一局域网。";
  }
  if (resultUrl !== url) return;
  if (message) {
    item.path = undefined;
    item.error = message;
    renderCurrent();
    prepareBatchSave();
    rememberBatch();
    return;
  }
  video.src = url;
  video.hidden = false;
  still.hidden = true;
  byId("empty").hidden = true;
  updateShortcutLinks();
  save.hidden = false;
  copyVideo.hidden = androidSelected();
  moveEffect.hidden = !Object.hasOwn(localPrompts, effect.value);
  if (androidSelected()) {
    updateStatus("动效已生成。下载 JPG 后，在支持动态照片的相册中打开。");
  } else {
    updateStatus(item.saved ? "这张已保存到相册。" : "动效已生成。轻点保存，交给快捷指令写入相册。");
  }
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    video.play().catch(() => {});
  }
}

save.addEventListener("click", () => {
  rememberBatch();
  if (androidSelected()) {
    updateStatus("正在下载动态照片。下载完成后，在相册中打开原文件。");
    return;
  }
  updateStatus("正在打开快捷指令。如果 Safari 弹出确认，请点「打开」。");
});

video.addEventListener("error", () => {
  if (!resultUrl) return;
  retryEffect.hidden = !items[active]?.file;
  updateStatus("短片预览无法加载。如果短片已过期，请重新生成。", true);
});

copyVideo.addEventListener("click", () => {
  if (!resultUrl) return;
  videoAddress.value = resultUrl;
  videoAddress.hidden = false;
  videoAddress.focus();
  videoAddress.select();
  let copied = false;
  try {
    // Clipboard API is often unavailable on an HTTP Wi-Fi address.
    copied = document.execCommand("copy");
  } catch {
    // Keep the address visible for manual copying.
  }
  if (copied) {
    videoAddress.hidden = true;
    copyVideo.focus();
    updateStatus("短片地址已复制。打开「快捷指令」，点你的实况指令运行。");
  } else {
    updateStatus("长按下方短片地址并复制，再到「快捷指令」里运行。");
  }
});

function rememberBatch() {
  try {
    const records = items.map(({ file, ...item }) => item);
    localStorage.setItem("live-photo-active-batch", JSON.stringify({
      batchId, batchJob, sessionPath, active, records, updated: Date.now(),
    }));
  } catch {
    // The batch stays usable in the current tab when browser storage is unavailable.
  }
}

async function sourceStore(files) {
  const database = await new Promise((resolve, reject) => {
    const request = indexedDB.open("live-photo-studio", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("selection");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error("Storage is unavailable."));
  });
  try {
    return await new Promise((resolve, reject) => {
      const transaction = database.transaction("selection", files ? "readwrite" : "readonly");
      const store = transaction.objectStore("selection");
      const request = files ? store.put({ batchId, files }, "current") : store.get("current");
      transaction.oncomplete = () => resolve(request.result);
      transaction.onabort = () => reject(transaction.error);
      transaction.onerror = () => reject(transaction.error);
    });
  } finally {
    database.close();
  }
}

async function restoreBatch() {
  try {
    const saved = JSON.parse(localStorage.getItem("live-photo-active-batch"));
    if (saved?.sessionPath === sessionPath && Date.now() - saved.updated < 60 * 60 * 1000) {
      batchId = saved.batchId;
      batchJob = saved.batchJob;
      items = saved.records;
      active = saved.active;
      const original = await sourceStore().catch(() => null);
      if (original?.batchId === batchId) {
        items.forEach((item, index) => { item.file = original.files[index]; });
      }
    }
  } catch {
    // A fresh selection can be made if no previous batch can be restored.
  }

  const outcome = callback.get("shortcut");
  const bulkOutcome = callback.get("bulk");
  const returnedJob = callback.get("job");
  let bulkResult;
  if (batchJob) {
    try {
      bulkResult = await syncBatchStatus(batchJob);
    } catch {
      // Existing single-photo results can still be used without batch status.
    }
  }
  if (callback.get("batch") === batchId) {
    const index = Number(callback.get("photo"));
    if (items[index]) {
      active = index;
      if (outcome === "success") items[index].saved = true;
      rememberBatch();
    }
  }
  setControlsBusy(false);
  await renderCurrent();
  prepareBatchSave();
  if (outcome === "success") updateStatus("已保存。可以预览并保存下一张。");
  if (outcome === "cancel") updateStatus("取消保存，可以重新点「保存为实况照片」。", true);
  if (outcome === "error") {
    const message = callback.get("errorMessage");
    if (/字典|dictionary/i.test(message || "")) {
      updateStatus("快捷指令没有收到视频。请重新生成这张，预览正常后再保存。", true);
    } else {
      updateStatus(message ? `快捷指令报错：${message}` : "未能保存，请确认已添加快捷指令。", true);
    }
  }
  if (bulkOutcome && callback.get("batch") === batchId) {
    const error = callback.get("errorMessage");
    if (bulkResult && bulkResult.saved.length && bulkOutcome === "success" &&
        !bulkResult.ready.length && !bulkResult.missing.length) {
      updateStatus(`已保存 ${bulkResult.saved.length} 张实况照片。`);
    } else if (bulkResult && bulkResult.saved.length) {
      updateStatus(`已保存 ${bulkResult.saved.length} 张，剩余照片可以继续保存。`, bulkOutcome === "error");
    } else {
      updateStatus(error || "未确认批量保存结果。请检查批量快捷指令，再继续保存。", true);
    }
  }
  if (outcome || returnedJob) {
    const clean = new URL(location.href);
    for (const field of ["shortcut", "batch", "photo", "bulk", "job", "result", "errorCode", "errorMessage"]) {
      clean.searchParams.delete(field);
    }
    history.replaceState(null, "", clean);
  }
}

async function jpegFromPhoto(blob) {
  const image = new Image();
  const originalUrl = URL.createObjectURL(blob);
  try {
    image.src = originalUrl;
    await image.decode();
    const scale = Math.min(1, 1440 / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(2, 2 * Math.round(image.naturalWidth * scale / 2));
    canvas.height = Math.max(2, 2 * Math.round(image.naturalHeight * scale / 2));
    const context = canvas.getContext("2d", { alpha: false });
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    return await new Promise((resolve, reject) => {
      canvas.toBlob((output) => {
        if (output) resolve(output);
        else reject(new Error("图片读取失败，请换一张。"));
      }, "image/jpeg", 0.94);
    });
  } catch {
    throw new Error("浏览器打不开这张图，请试试 JPG 或 PNG。");
  } finally {
    URL.revokeObjectURL(originalUrl);
  }
}

function renderCurrent() {
  const item = items[active];
  if (!item) return;
  setPhotoView(item);
  clearMotion();
  nextPhoto.hidden = active >= items.length - 1;
  effect.value = item.effect;
  level.value = item.level;
  level.disabled = busy || item.effect === "still";
  const isLocal = Object.hasOwn(localPrompts, item.effect);
  renderQueue();
  if (item.path) {
    return showResult(item);
  } else if (item.file && isLocal && !item.point && !item.error) {
    positionTarget.hidden = false;
    updateStatus(localPrompts[item.effect]);
  } else if (!item.file) {
    updateStatus("浏览器没有保留原图，请重新选择这张照片。", true);
  } else {
    retryEffect.hidden = false;
    moveEffect.hidden = !isLocal;
    updateStatus(item.error || "点「重新生成」处理这张照片。", Boolean(item.error));
  }
}

async function generateItem(item) {
  item.path = undefined;
  item.saved = false;
  item.error = undefined;
  const isLocal = Object.hasOwn(localPrompts, item.effect);
  if (isLocal && !item.point) return;
  try {
    const jpeg = await jpegFromPhoto(item.file);
    const options = new URLSearchParams({ effect: item.effect, level: item.level });
    if (isLocal) {
      options.set("x", item.point.x.toFixed(5));
      options.set("y", item.point.y.toFixed(5));
    }
    const response = await fetch(`${sessionPath}/convert?${options}`, {
      method: "POST", headers: { "Content-Type": "image/jpeg" }, body: jpeg,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    item.path = result.path;
  } catch (error) {
    item.error = error.message || "生成失败，请重试。";
  }
}

async function startBatch(files) {
  active = 0;
  batchJob = undefined;
  batchLaunching = false;
  batchId = Array.from(crypto.getRandomValues(new Uint8Array(12)),
    (byte) => byte.toString(16).padStart(2, "0")).join("");
  items = files.map((selected) => ({
    name: selected.name || "测试样片", file: selected, effect: effect.value, level: level.value,
  }));
  setPhotoView(items[0]);
  clearMotion();
  renderQueue();
  const stored = sourceStore(files).catch(() => null);
  for (const [index, item] of items.entries()) {
    if (!Object.hasOwn(localPrompts, item.effect)) {
      updateStatus(`正在生成第 ${index + 1} 张，共 ${items.length} 张…`);
      await generateItem(item);
    }
    const state = photoList.children[index]?.firstElementChild?.lastElementChild;
    if (state) state.textContent = photoState(item);
    if (items.length > 1) renderQueueStatus();
  }
  await stored;
  rememberBatch();
}

async function updateActive(changes) {
  const item = items[active];
  if (!item || busy) return;
  setControlsBusy(true);
  clearMotion();
  Object.assign(item, changes);
  renderQueue();
  if (item.file) {
    updateStatus("正在生成 3 秒动效…");
    await generateItem(item);
  }
  setControlsBusy(false);
  renderCurrent();
  prepareBatchSave();
  rememberBatch();
}

file.addEventListener("change", async () => {
  const selected = Array.from(file.files);
  file.value = "";
  if (!selected.length || busy) return;
  setControlsBusy(true);
  try {
    await startBatch(selected);
  } finally {
    setControlsBusy(false);
    renderCurrent();
    prepareBatchSave();
  }
});

sample.addEventListener("click", async () => {
  if (busy) return;
  setControlsBusy(true);
  try {
    const response = await fetch(`${sessionPath}/sample.jpg`);
    if (!response.ok) throw new Error("加载样图失败，请重新扫描电脑上的二维码。");
    await startBatch([await response.blob()]);
    setControlsBusy(false);
    renderCurrent();
    prepareBatchSave();
  } catch (error) {
    setControlsBusy(false);
    updateStatus(error.message || "加载样图失败。", true);
  }
});

effect.addEventListener("change", () => {
  if (items[active]?.file) updateActive({ effect: effect.value, point: undefined });
  else setControlsBusy(false);
});

level.addEventListener("change", () => {
  if (items[active]?.file) updateActive({ level: level.value });
});

moveEffect.addEventListener("click", () => updateActive({ point: undefined }));
retryEffect.addEventListener("click", () => updateActive({}));
nextPhoto.addEventListener("click", () => {
  if (busy || active >= items.length - 1) return;
  active += 1;
  renderCurrent();
  rememberBatch();
});

positionTarget.addEventListener("click", (event) => {
  const box = still.getBoundingClientRect();
  const { naturalWidth, naturalHeight } = still;
  if (!naturalWidth || !naturalHeight) return;
  const scale = Math.min(box.width / naturalWidth, box.height / naturalHeight);
  const width = naturalWidth * scale;
  const height = naturalHeight * scale;
  const x = event.detail ? (event.clientX - box.left - (box.width - width) / 2) / width : 0.5;
  const y = event.detail ? (event.clientY - box.top - (box.height - height) / 2) / height : 0.5;
  if (x < 0 || x > 1 || y < 0 || y > 1) {
    updateStatus("请点照片里面的区域。", true);
    return;
  }
  updateActive({ point: { x, y } });
});

setControlsBusy(true);
if (isDesktop) {
  const phoneLink = byId("phone-link");
  async function refreshPairing() {
    const response = await fetch("/local-info", { cache: "no-store" });
    if (!response.ok) throw new Error("无法读取电脑地址。");
    const { phoneUrl } = await response.json();
    sessionPath = new URL(phoneUrl).pathname;
    if (phoneLink.getAttribute("href") !== phoneUrl) {
      phoneLink.href = phoneUrl;
      phoneLink.textContent = phoneUrl;
      byId("qr").src = `/local-qr.svg?v=${encodeURIComponent(phoneUrl)}`;
    }
    byId("pair").hidden = false;
  }
  refreshPairing().then(() => {
    setInterval(() => {
      if (!document.hidden) refreshPairing().catch(() => {});
    }, 15000);
    return restoreBatch();
  }).catch(() => updateStatus("配对信息加载失败，请重开电脑工具。", true));
} else {
  document.body.classList.add("phone");
  restoreBatch();
}
