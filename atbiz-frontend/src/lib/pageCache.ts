type CacheEntry<T> = {
  data: T;
  timestamp: number;
};

const cacheStore = new Map<string, CacheEntry<unknown>>();

const DEFAULT_MAX_AGE_MS = 5 * 60 * 1000; // 5 minutes
const DEFAULT_FRESH_MS = 60 * 1000; // 1 minute before background revalidate

export function getPageCache<T>(
  key: string,
  maxAgeMs: number = DEFAULT_MAX_AGE_MS,
  freshMs: number = DEFAULT_FRESH_MS
): { data: T; isFresh: boolean } | null {
  const entry = cacheStore.get(key);
  if (!entry) return null;
  const age = Date.now() - entry.timestamp;
  if (age > maxAgeMs) {
    cacheStore.delete(key);
    return null;
  }
  return {
    data: entry.data as T,
    isFresh: age <= freshMs,
  };
}

export function setPageCache<T>(key: string, data: T): void {
  cacheStore.set(key, { data, timestamp: Date.now() });
}

export function invalidatePageCache(prefix?: string): void {
  if (!prefix) {
    cacheStore.clear();
    return;
  }
  for (const key of cacheStore.keys()) {
    if (key.startsWith(prefix)) {
      cacheStore.delete(key);
    }
  }
}
