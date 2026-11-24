/**
 * Dev builds only (`__DEV__`): a small warning when the API runs an older commit than this app,
 * so a test against stale server code is noticed at once. Checks /health on start and whenever
 * the app comes back to the foreground. Release builds render nothing and never ask.
 */
import Ionicons from "@expo/vector-icons/Ionicons";
import { useEffect, useState } from "react";
import { AppState, StyleSheet, Text, View } from "react-native";
import { useTranslation } from "react-i18next";
import type { HealthResponse } from "@routewise/shared";

import { apiUrl } from "../auth/AuthProvider";
import { apiIsBehind, appBuild, type Build } from "../devApiCheck";
import { colors } from "../theme";

export function DevApiBanner({
  dev = __DEV__,
  build = appBuild(),
  baseUrl = apiUrl(),
  fetchImpl = fetch,
}: {
  dev?: boolean;
  build?: Build;
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}) {
  const { t } = useTranslation();
  const [behind, setBehind] = useState<string | null>(null);
  const appCommit = build.commit;
  const appTime = build.commitTime;

  useEffect(() => {
    if (!dev) return;
    let live = true;
    const check = async () => {
      try {
        const res = await fetchImpl(`${baseUrl.replace(/\/+$/, "")}/health`);
        const api = (await res.json()) as HealthResponse;
        if (live) setBehind(apiIsBehind({ commit: appCommit, commitTime: appTime }, api) ? api.commit : null);
      } catch {
        if (live) setBehind(null); // API unreachable: the screens already say so
      }
    };
    void check();
    const sub = AppState.addEventListener("change", (s) => {
      if (s === "active") void check();
    });
    return () => {
      live = false;
      sub.remove();
    };
  }, [dev, baseUrl, fetchImpl, appCommit, appTime]);

  if (!dev || !behind) return null;
  return (
    <View style={styles.banner} testID="dev-api-behind" accessibilityRole="alert">
      <Ionicons name="construct-outline" size={18} color={colors.warning} />
      <Text style={styles.text}>{t("dev.apiBehind", { api: behind, app: appCommit ?? "" })}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  banner: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    padding: 10,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.warning,
    backgroundColor: colors.warningBg,
  },
  text: { fontSize: 14, color: colors.text, flexShrink: 1 },
});
