// The phone's outbox: expo-sqlite, in the same private database as the route cache.
import * as SQLite from "expo-sqlite";

import { sqliteOutboxStore, type OutboxDb } from "./store";

export const deviceOutboxStore = sqliteOutboxStore(
  () => SQLite.openDatabaseAsync("routewise-driver.db") as unknown as Promise<OutboxDb>,
);
