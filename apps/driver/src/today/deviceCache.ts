// The phone's cache: expo-sqlite in the app's private storage. Kept apart from cache.ts so the
// rules can be tested without the native module.
import * as SQLite from "expo-sqlite";

import { createTodayCache, sqliteRowStore, type SqliteDb } from "./cache";

export const deviceTodayCache = createTodayCache(
  sqliteRowStore(() => SQLite.openDatabaseAsync("routewise-driver.db") as Promise<SqliteDb>),
);
