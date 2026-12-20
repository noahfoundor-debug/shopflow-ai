import { DEFAULT_RIGHTS_DAYS, DEFAULT_SHOP_CATEGORY } from "./contract.js";

const PREFIX = "shopflow.fe02";
const MAX_INLINE_PREVIEW_BYTES = 1024 * 1024;

function safeGet(storage, key) {
  try {
    return storage.getItem(key);
  } catch {
    return null;
  }
}

function safeSet(storage, key, value) {
  try {
    storage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

function safeRemove(storage, key) {
  try {
    storage.removeItem(key);
  } catch {
    // ignore storage errors
  }
}

function readJson(storage, key, fallback) {
  const raw = safeGet(storage, key);
  if (!raw) return fallback;
  try {
    return JSON.parse(raw);
  } catch {
    return fallback;
  }
}

export function createStore(win = globalThis) {
  const local = win.localStorage;
  const session = win.sessionStorage;

  return {
    getShopId() {
      return safeGet(local, `${PREFIX}.shopId`) || "";
    },
    setShopId(id) {
      if (id) safeSet(local, `${PREFIX}.shopId`, id);
      else safeRemove(local, `${PREFIX}.shopId`);
    },
    getSettings() {
      return {
        tenant: safeGet(local, `${PREFIX}.tenant`) || "local-dev",
        grant: safeGet(local, `${PREFIX}.grant`) || "synthetic-grant",
        rightsDays: Number(safeGet(local, `${PREFIX}.rightsDays`)) || DEFAULT_RIGHTS_DAYS,
        token: safeGet(session, `${PREFIX}.token`) || "",
      };
    },
    saveSettings(settings) {
      if (settings.tenant !== undefined) safeSet(local, `${PREFIX}.tenant`, settings.tenant.trim() || "local-dev");
      if (settings.grant !== undefined) safeSet(local, `${PREFIX}.grant`, settings.grant.trim() || "synthetic-grant");
      if (settings.rightsDays !== undefined) {
        const days = Math.max(1, Math.min(3650, Number(settings.rightsDays) || DEFAULT_RIGHTS_DAYS));
        safeSet(local, `${PREFIX}.rightsDays`, String(days));
      }
      if (settings.token !== undefined) {
        if (settings.token) safeSet(session, `${PREFIX}.token`, settings.token.trim());
        else safeRemove(session, `${PREFIX}.token`);
      }
    },
    getPhotos(shopId) {
      if (!shopId) return [];
      const rows = readJson(local, `${PREFIX}.photos.${shopId}`, []);
      return Array.isArray(rows) ? rows.filter((row) => row && typeof row.assetHash === "string") : [];
    },
    savePhotos(shopId, photos) {
      if (!shopId) return;
      const serializable = photos.map((photo) => ({
        assetHash: photo.assetHash,
        category: photo.category,
        name: photo.name,
        size: photo.size,
        width: photo.width || 0,
        height: photo.height || 0,
        trace: photo.trace || "",
        validation: photo.validation || null,
        previewDataUrl:
          photo.previewDataUrl && photo.size <= MAX_INLINE_PREVIEW_BYTES ? photo.previewDataUrl : "",
      }));
      safeSet(local, `${PREFIX}.photos.${shopId}`, JSON.stringify(serializable));
    },
    getDraft(shopId) {
      if (!shopId) return {};
      return readJson(local, `${PREFIX}.draft.${shopId}`, {}) || {};
    },
    saveDraft(shopId, draft) {
      if (!shopId) return;
      safeSet(local, `${PREFIX}.draft.${shopId}`, JSON.stringify(draft));
    },
    clearShopData(shopId) {
      if (!shopId) return;
      safeRemove(local, `${PREFIX}.photos.${shopId}`);
      safeRemove(local, `${PREFIX}.draft.${shopId}`);
    },
  };
}

export function defaultShopForm() {
  return { name: "", category: DEFAULT_SHOP_CATEGORY };
}
