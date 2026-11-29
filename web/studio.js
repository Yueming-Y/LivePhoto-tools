"use strict";

const byId = (id) => document.getElementById(id);
const file = byId("file");
const status = byId("status");
const still = byId("still");
const video = byId("motion");
const save = byId("save");
const effect = byId("effect");
const level = byId("level");
const sample = byId("sample");
const positionTarget = byId("pick-position");
const moveEffect = byId("move-effect");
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
try {
  shortcutNameField.value = localStorage.getItem(shortcutNameKey) || defaultShortcutName;
} catch {
  // The name can still be entered for this page when browser storage is unavailable.
}
const isDesktop = location.pathname === "/";
let sessionPath = location.pathname;
let photo;
let previewUrl;
let point;

function updateStatus(message, isError = false) {
  status.textContent = message;
  status.classList.toggle("error", isError);
}

function clearMotion() {
  save.hidden = true;
  save.removeAttribute("href");
  positionTarget.hidden = true;
  moveEffect.hidden = true;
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

function setPhoto(jpeg, name) {
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  photo = jpeg;
  previewUrl = URL.createObjectURL(jpeg);
  still.src = previewUrl;
  video.poster = previewUrl;
  byId("file-name").textContent = name;
  byId("pick-label").textContent = "更换照片";
}

function setControlsBusy(busy) {
  file.disabled = busy;
  sample.disabled = busy;
  effect.disabled = busy;
  level.disabled = busy || effect.value === "still";
}

function updateShortcutLinks() {
  const name = shortcutNameField.value.trim() || defaultShortcutName;
  shortcutCheck.href = `shortcuts://open-shortcut?${new URLSearchParams({ name })}`;
  if (!resultUrl) return;
  const callbackPage = new URL(location.pathname, location.origin);
  const params = new URLSearchParams({ name, input: "text", text: resultUrl });
  for (const outcome of ["success", "error", "cancel"]) {
    callbackPage.searchParams.set("shortcut", outcome);
    params.set(`x-${outcome}`, callbackPage.href);
  }
  save.href = `shortcuts://x-callback-url/run-shortcut?${params}`;
}

shortcutNameField.addEventListener("input", () => {
  try {
    localStorage.setItem(shortcutNameKey, shortcutNameField.value.trim());
  } catch {
    // The visible field is enough to update the links for this page.
  }
  updateShortcutLinks();
});
updateShortcutLinks();

function showResult(path) {
  resultUrl = new URL(path, location.origin).href;
  video.src = resultUrl;
  video.hidden = false;
  still.hidden = true;
  byId("empty").hidden = true;
  updateShortcutLinks();
  save.hidden = false;
  copyVideo.hidden = false;
  moveEffect.hidden = !Object.hasOwn(localPrompts, effect.value);
  updateStatus("动效已生成。轻点保存，交给快捷指令写入相册。");
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    video.play().catch(() => {});
  }
}

save.addEventListener("click", () => {
  updateStatus("正在打开快捷指令。如果 Safari 弹出确认，请点「打开」。");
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

const callback = new URLSearchParams(location.search);
if (callback.get("shortcut") === "success") {
  updateStatus("快捷指令已完成。请到「照片」里查看新生成的实况。");
}
if (callback.get("shortcut") === "cancel") {
  updateStatus("快捷指令已取消。可以重新选图或试用样片。", true);
}
if (callback.get("shortcut") === "error") {
  const message = callback.get("errorMessage");
  updateStatus(message ? `快捷指令报错：${message}` : "快捷指令未完成，请确认已添加「保存局域网实况」。", true);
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

async function renderMotion(loadPhoto) {
  if (file.disabled) return;
  clearMotion();
  updateStatus("正在生成 3 秒动效…");
  setControlsBusy(true);
  try {
    if (loadPhoto) {
      const { jpeg, name } = await loadPhoto();
      setPhoto(jpeg, name);
      point = undefined;
      still.hidden = false;
      byId("empty").hidden = true;
    }
    const isLocal = Object.hasOwn(localPrompts, effect.value);
    if (isLocal && !point) {
      positionTarget.hidden = false;
      updateStatus(localPrompts[effect.value]);
      return;
    }
    const options = new URLSearchParams({ effect: effect.value, level: level.value });
    if (isLocal) {
      options.set("x", point.x.toFixed(5));
      options.set("y", point.y.toFixed(5));
    }
    const response = await fetch(`${sessionPath}/convert?${options}`, {
      method: "POST", headers: { "Content-Type": "image/jpeg" }, body: photo,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    showResult(result.path);
  } catch (error) {
    updateStatus(error.message || "生成失败，请重试。", true);
  } finally {
    setControlsBusy(false);
  }
}

file.addEventListener("change", () => {
  const selected = file.files[0];
  if (!selected || file.disabled) return;
  file.value = "";
  renderMotion(async () => ({ jpeg: await jpegFromPhoto(selected), name: selected.name }));
});

sample.addEventListener("click", () => {
  renderMotion(async () => {
    const response = await fetch(`${sessionPath}/sample.jpg`);
    if (!response.ok) throw new Error("加载样图失败，请重新扫描电脑上的二维码。");
    return { jpeg: await response.blob(), name: "测试样片" };
  });
});

effect.addEventListener("change", () => {
  point = undefined;
  if (photo) renderMotion();
  else setControlsBusy(false);
});

level.addEventListener("change", () => {
  if (photo) renderMotion();
});

moveEffect.addEventListener("click", () => {
  point = undefined;
  renderMotion();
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
  point = { x, y };
  renderMotion();
});

if (isDesktop) {
  setControlsBusy(true);
  fetch("/local-info").then((response) => {
    if (!response.ok) throw new Error();
    return response.json();
  }).then(({ phoneUrl }) => {
    sessionPath = new URL(phoneUrl).pathname;
    byId("pair").hidden = false;
    byId("qr").src = "/local-qr.svg";
    byId("phone-link").href = phoneUrl;
    byId("phone-link").textContent = phoneUrl;
    setControlsBusy(false);
  }).catch(() => updateStatus("配对信息加载失败，请重开电脑工具。", true));
} else {
  document.body.classList.add("phone");
}
