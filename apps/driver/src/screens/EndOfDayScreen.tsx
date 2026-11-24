/**
 * End of day (#60): what happened on the route (delivered, couldn't deliver, not attempted),
 * the cash to hand in and any amount that differs from what was due, and End route.
 *
 * End route goes through the outbox like every other action (it may be tapped at a depot with
 * no signal), but it's only offered once nothing else is waiting to send, so the summary the
 * driver confirms is the one the server ends with. Stops left are confirmed first: they go back
 * to the dispatcher. Once the server has the End, the customers' details leave the phone
 * (TodayProvider.routeEnded); this summary stays, from statuses and amounts only.
 */
import Ionicons from "@expo/vector-icons/Ionicons";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { useTranslation } from "react-i18next";

import { useOptionalOutbox, useRouteView } from "../outbox/OutboxProvider";
import { colors, TOUCH } from "../theme";
import { daySummary, formatDeviceTime, formatRupees } from "../today/model";
import { useToday } from "../today/TodayProvider";

export function EndOfDayScreen({ onBack }: { onBack: () => void }) {
  const { t } = useTranslation();
  const view = useRouteView();
  const outbox = useOptionalOutbox();
  const today = useToday();
  const [confirming, setConfirming] = useState(false);
  const [ending, setEnding] = useState(false);
  const route = view.route;
  const cashUnknown = route != null && route.status !== "planned" && daySummary(route).cashPaise === null;
  const { refresh } = today;
  // A route saved before the server sent the cash on each stop: ask for a fresh one, once.
  useEffect(() => {
    if (cashUnknown) void refresh();
  }, [cashUnknown, refresh]);

  if (!route || route.status === "planned") {
    return (
      <View style={[styles.page, styles.missing]} testID="summary-missing">
        <Ionicons name="calendar-clear-outline" size={40} color={colors.textMuted} />
        <Text style={styles.missingText}>{t("summary.noRoute")}</Text>
        <Pressable accessibilityRole="button" onPress={onBack} style={styles.secondary}>
          <Text style={styles.secondaryText}>{t("summary.back")}</Text>
        </Pressable>
      </View>
    );
  }

  const sum = daySummary(route);
  const ended = route.status === "completed";
  // Everything else must reach the server first (the End itself counts once it's queued).
  const waiting = outbox?.unsent ?? 0;
  const canEnd = outbox !== null && !ended && waiting === 0 && !ending;

  async function endNow() {
    if (!outbox || !route) return;
    setEnding(true);
    try {
      await outbox.endRoute(route);
    } finally {
      setEnding(false);
      setConfirming(false);
    }
  }

  return (
    <ScrollView style={styles.page} contentContainerStyle={styles.content} testID="end-of-day">
      <View style={styles.card}>
        <Text style={styles.title} accessibilityRole="header">
          {ended ? t("summary.endedTitle") : t("summary.title")}
        </Text>
        {route.vehicle.registrationNumber ? (
          <Text style={styles.meta}>
            {t("today.vehicle", {
              registration: route.vehicle.registrationNumber,
            })}
          </Text>
        ) : null}
        {ended && route.completedAt ? (
          <Text style={styles.meta} testID="ended-at">
            {t("summary.endedAt", {
              time: formatDeviceTime(t, new Date(route.completedAt)),
            })}
          </Text>
        ) : null}
        {ended && view.endWaiting ? (
          <Text style={styles.waitingText} testID="end-waiting">
            {t("summary.endWaiting")}
          </Text>
        ) : null}
      </View>

      <View style={styles.tiles}>
        <Tile
          testID="count-delivered"
          label={t("summary.delivered")}
          value={sum.delivered}
          color={colors.success}
          icon="checkmark-circle"
        />
        <Tile
          testID="count-failed"
          label={t("summary.failed")}
          value={sum.failed}
          color={colors.error}
          icon="close-circle"
        />
        <Tile
          testID="count-not-attempted"
          label={t("summary.notAttempted")}
          value={sum.notAttempted}
          color={colors.warning}
          icon="time-outline"
        />
      </View>

      <View style={[styles.card, sum.cashPaise !== 0 && styles.cashCard]} testID="cash-total">
        <Text style={styles.label}>{t("summary.cashTitle")}</Text>
        {sum.cashPaise === null ? (
          <>
            <Text style={styles.value} testID="cash-unknown">
              {t("summary.cashUnknown")}
            </Text>
            <Pressable
              testID="cash-check-again"
              accessibilityRole="button"
              disabled={today.refreshing}
              onPress={() => void today.refresh()}
              style={({ pressed }) => [styles.secondary, pressed && styles.pressed]}
            >
              <Text style={styles.secondaryText}>{t("today.checkAgain")}</Text>
            </Pressable>
          </>
        ) : sum.cashPaise > 0 ? (
          <Text style={styles.cash}>{formatRupees(sum.cashPaise)}</Text>
        ) : (
          <Text style={styles.value}>{t("summary.cashNone")}</Text>
        )}
      </View>

      {sum.cashMismatches.length ? (
        <View style={[styles.card, styles.mismatchCard]} testID="cash-mismatches" accessibilityRole="alert">
          <View style={styles.row}>
            <Ionicons name="alert-circle" size={22} color={colors.error} />
            <Text style={[styles.label, { color: colors.error }]}>{t("summary.mismatchTitle")}</Text>
          </View>
          {sum.cashMismatches.map((m) => (
            <Text key={m.stop.id} style={styles.value} testID={`mismatch-${m.stop.sequence}`}>
              {t("summary.mismatch", {
                n: m.stop.sequence,
                ref: m.stop.externalRef,
                collected: formatRupees(m.collectedPaise),
                due: formatRupees(m.duePaise),
              })}
            </Text>
          ))}
        </View>
      ) : null}

      {!ended && outbox ? (
        <View style={styles.card}>
          {waiting > 0 ? (
            <Text style={styles.blocked} testID="end-blocked" accessibilityLiveRegion="polite">
              {t("summary.waitingFirst", { count: waiting })}
            </Text>
          ) : null}
          {confirming ? (
            <>
              <Text style={styles.value} testID="end-confirm-text">
                {t("summary.confirmLeft", { count: sum.notAttempted })}
              </Text>
              <Pressable
                testID="end-confirm"
                accessibilityRole="button"
                accessibilityState={{ disabled: !canEnd, busy: ending }}
                disabled={!canEnd}
                onPress={() => void endNow()}
                style={({ pressed }) => [styles.primary, !canEnd && styles.disabledSolid, pressed && styles.pressed]}
              >
                <Text style={styles.primaryText}>{ending ? t("summary.ending") : t("summary.confirm")}</Text>
              </Pressable>
              <Pressable
                testID="end-cancel"
                accessibilityRole="button"
                onPress={() => setConfirming(false)}
                style={({ pressed }) => [styles.secondary, pressed && styles.pressed]}
              >
                <Text style={styles.secondaryText}>{t("summary.cancel")}</Text>
              </Pressable>
            </>
          ) : (
            <>
              <Pressable
                testID="end-route"
                accessibilityRole="button"
                accessibilityState={{ disabled: !canEnd, busy: ending }}
                disabled={!canEnd}
                // Stops left go back to dispatch: say so first. Otherwise end straight away.
                onPress={() => (sum.notAttempted > 0 ? setConfirming(true) : void endNow())}
                style={({ pressed }) => [styles.primary, !canEnd && styles.disabledSolid, pressed && styles.pressed]}
              >
                <Ionicons name="flag" size={22} color={colors.onBrand} />
                <Text style={styles.primaryText}>{ending ? t("summary.ending") : t("summary.end")}</Text>
              </Pressable>
              <Text style={styles.meta}>{t("summary.endHint")}</Text>
            </>
          )}
        </View>
      ) : null}

      <Pressable
        testID="summary-back"
        accessibilityRole="button"
        onPress={onBack}
        style={({ pressed }) => [styles.secondary, pressed && styles.pressed]}
      >
        <Text style={styles.secondaryText}>{t("summary.back")}</Text>
      </Pressable>
    </ScrollView>
  );
}

function Tile({
  label,
  value,
  color,
  icon,
  testID,
}: {
  label: string;
  value: number;
  color: string;
  icon: keyof typeof Ionicons.glyphMap;
  testID: string;
}) {
  return (
    <View style={styles.tile} testID={testID} accessible accessibilityLabel={`${label}: ${value}`}>
      <Ionicons name={icon} size={22} color={color} />
      <Text style={styles.tileValue}>{value}</Text>
      <Text style={styles.tileLabel}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.page },
  content: { padding: 16, gap: 12, paddingBottom: 32 },
  card: { backgroundColor: colors.card, borderRadius: 12, padding: 16, gap: 8 },
  cashCard: {
    backgroundColor: colors.warningBg,
    borderWidth: 1,
    borderColor: colors.warning,
  },
  mismatchCard: {
    backgroundColor: colors.errorBg,
    borderWidth: 1,
    borderColor: colors.error,
  },
  title: { fontSize: 24, fontWeight: "700", color: colors.text },
  meta: { fontSize: 15, color: colors.textMuted },
  label: {
    fontSize: 15,
    color: colors.textMuted,
    fontWeight: "600",
    flexShrink: 1,
  },
  value: { fontSize: 17, color: colors.text },
  cash: { fontSize: 32, fontWeight: "700", color: colors.text },
  row: { flexDirection: "row", alignItems: "center", gap: 8 },
  tiles: { flexDirection: "row", gap: 8 },
  tile: {
    flex: 1,
    backgroundColor: colors.card,
    borderRadius: 12,
    padding: 12,
    gap: 4,
    alignItems: "flex-start",
  },
  tileValue: { fontSize: 28, fontWeight: "700", color: colors.text },
  tileLabel: { fontSize: 14, color: colors.textMuted },
  waitingText: { fontSize: 15, color: colors.warning, fontWeight: "600" },
  blocked: { fontSize: 15, color: colors.error },
  primary: {
    minHeight: TOUCH + 4,
    borderRadius: 10,
    backgroundColor: colors.brand,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
  primaryText: { color: colors.onBrand, fontSize: 19, fontWeight: "700" },
  disabledSolid: { backgroundColor: colors.textMuted },
  secondary: {
    minHeight: TOUCH,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: colors.brand,
    backgroundColor: colors.card,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 16,
  },
  secondaryText: { color: colors.brand, fontSize: 18, fontWeight: "600" },
  pressed: { opacity: 0.8 },
  missing: {
    alignItems: "center",
    justifyContent: "center",
    padding: 24,
    gap: 16,
  },
  missingText: { fontSize: 18, color: colors.text, textAlign: "center" },
});
