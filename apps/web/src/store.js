import { DEFAULT_DEV_USER, DEFAULT_SHOP_CATEGORY, DEFAULT_TENANT } from "./contract.js";

const PREFIX = "shopflow.fe02";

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
  const tokenKey = (tenant,user)=>PREFIX+".shopToken."+JSON.stringify([tenant,user]);

  return {
    getShopSession() {
      const data = readJson(local, `${PREFIX}.shopSession`, null);
      if (data && typeof data.shopId === "string" && data.shopId) {
        return {
          shopId: data.shopId,
          tenant: typeof data.tenant === "string" && data.tenant ? data.tenant : DEFAULT_TENANT,
          owner: typeof data.owner === "string" ? data.owner : "",
        };
      }
      const legacyId = safeGet(local, `${PREFIX}.shopId`);
      if (legacyId) {
        const settings = this.getSettings();
        return { shopId: legacyId, tenant: settings.tenant, owner: settings.devUser };
      }
      return null;
    },
    setShopSession(sessionData) {
      if (sessionData?.shopId) {
        safeSet(local, `${PREFIX}.shopSession`, JSON.stringify({
          shopId: sessionData.shopId,
          tenant: sessionData.tenant || DEFAULT_TENANT,
          owner: sessionData.owner || "",
        }));
      } else {
        safeRemove(local, `${PREFIX}.shopSession`);
      }
      safeRemove(local, `${PREFIX}.shopId`);
    },
    getSettings() {
      const devUser = safeGet(local, PREFIX+".devUser") || DEFAULT_DEV_USER;
      const tenant = safeGet(local, PREFIX+".tenant") || DEFAULT_TENANT;
      return {devUser,tenant,token:safeGet(session,tokenKey(tenant,devUser)) || ""};
    },
    saveSettings(settings) {
      if (settings.devUser !== undefined) {
        safeSet(local, `${PREFIX}.devUser`, settings.devUser.trim() || DEFAULT_DEV_USER);
      }
      if (settings.tenant !== undefined) {
        safeSet(local, `${PREFIX}.tenant`, settings.tenant.trim() || DEFAULT_TENANT);
      }
      if (settings.token !== undefined) {
        const {tenant,devUser} = this.getSettings();
        const key = tokenKey(tenant,devUser);
        if (settings.token) safeSet(session,key,settings.token.trim());
        else safeRemove(session,key);
      }
    },
    getDraft(shopKey) {
      if (!shopKey) return {};
      const key = `${PREFIX}.draft.${shopKey}`;
      return {...readJson(local,key,{}), ...readJson(session,key,{})};
    },
    saveDraft(shopKey, draft) {
      if (!shopKey) return;
      const key = `${PREFIX}.draft.${shopKey}`;
      const {previewByKey,confirmationByKey,...publicDraft} = draft;
      safeSet(local,key,JSON.stringify(publicDraft));
      safeSet(session,key,JSON.stringify({previewByKey,confirmationByKey}));
    },
  };
}

export function defaultShopForm() {
  return { name: "", category: DEFAULT_SHOP_CATEGORY };
}
