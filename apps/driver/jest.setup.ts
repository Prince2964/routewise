// Native modules don't exist under Jest: secure storage becomes an in-memory map (cleared
// between tests by `__reset`), and the phone's language is English unless a test says otherwise.

jest.mock("expo-secure-store", () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: jest.fn(async (k: string) => store.get(k) ?? null),
    setItemAsync: jest.fn(async (k: string, v: string) => void store.set(k, v)),
    deleteItemAsync: jest.fn(async (k: string) => void store.delete(k)),
    __reset: () => store.clear(),
  };
});

jest.mock("expo-localization", () => ({
  getLocales: jest.fn(() => [{ languageCode: "en", languageTag: "en-IN" }]),
}));

// No native SQLite under Jest: the device cache is an empty no-op. Tests that need a cache
// pass memoryRowStore() through createTodayCache.
jest.mock("expo-sqlite", () => ({
  openDatabaseAsync: jest.fn(async () => ({
    execAsync: async () => undefined,
    runAsync: async () => ({}),
    getFirstAsync: async () => null,
  })),
}));

beforeEach(() => {
  (jest.requireMock("expo-secure-store") as { __reset: () => void }).__reset();
});
