/**
 * One stop (#15): who, where, when, how much cash, and the two actions a driver needs on the
 * road: Navigate (Google Maps, turn by turn) and Call customer. Once the route has started,
 * "Delivered" (photo, cash) and "Couldn't deliver" (a reason) record the outcome (#16).
 */
import Ionicons from "@expo/vector-icons/Ionicons";
import { useState } from "react";
import { Linking, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { useTranslation } from "react-i18next";

import { formatPhone } from "../auth/phone";
import { StatusChip } from "../components/StatusChip";
import { colors, TOUCH } from "../theme";
import { useOptionalOutbox, useRouteView } from "../outbox/OutboxProvider";
import { formatClock, formatRupees, formatWindow, isDone, mapsUrl, telUrl } from "../today/model";

export function StopScreen({
  stopId,
  onBack,
  onFail,
  onDeliver,
}: {
  stopId: string;
  onBack: () => void;
  /** Open the failed-delivery form. */
  onFail?: () => void;
  /** Open the delivered form (photo, cash). */
  onDeliver?: () => void;
}) {
  const { t } = useTranslation();
  const view = useRouteView();
  const outbox = useOptionalOutbox();
  const [problem, setProblem] = useState<string | null>(null);
  const route = view.route;
  const stop = route?.stops.find((s) => s.id === stopId) ?? null;

  if (!route || !stop) {
    // Withdrawn while open, or an old link.
    return (
      <View style={[styles.page, styles.missing]} testID="stop-missing">
        <Ionicons name="alert-circle-outline" size={40} color={colors.textMuted} />
        <Text style={styles.missingText}>{t("stop.notFound")}</Text>
        <Pressable accessibilityRole="button" onPress={onBack} style={styles.secondary}>
          <Text style={styles.secondaryText}>{t("stop.back")}</Text>
        </Pressable>
      </View>
    );
  }

  const window = formatWindow(t, stop.timeWindowStartS, stop.timeWindowEndS);

  async function open(url: string, failure: string) {
    setProblem(null);
    try {
      await Linking.openURL(url);
    } catch {
      setProblem(failure);
    }
  }

  return (
    <ScrollView style={styles.page} contentContainerStyle={styles.content} testID="stop-screen">
      <View style={styles.card}>
        <Text style={styles.meta}>
          {t("today.stopOf", { n: stop.sequence, total: route.stops.length })}
        </Text>
        <Text style={styles.name} accessibilityRole="header">
          {stop.customerName ?? stop.externalRef}
        </Text>
        <StatusChip status={stop.status} />
      </View>

      {/* An ended route has no address or pin on the phone any more (#60). */}
      {stop.address || stop.location ? (
        <Pressable
          testID="navigate"
          accessibilityRole="button"
          onPress={() => void open(mapsUrl(stop), t("stop.cantOpenMaps"))}
          style={({ pressed }) => [styles.primary, pressed && styles.pressed]}
        >
          <Ionicons name="navigate" size={24} color={colors.onBrand} />
          <Text style={styles.primaryText}>{t("stop.navigate")}</Text>
        </Pressable>
      ) : null}

      {route.status === "completed" ? null : stop.customerPhone ? (
        <Pressable
          testID="call"
          accessibilityRole="button"
          accessibilityHint={formatPhone(stop.customerPhone)}
          onPress={() => void open(telUrl(stop.customerPhone!), t("stop.cantCall"))}
          style={({ pressed }) => [styles.secondary, styles.withIcon, pressed && styles.pressed]}
        >
          <Ionicons name="call" size={22} color={colors.brand} />
          <Text style={styles.secondaryText}>{t("stop.call")}</Text>
        </Pressable>
      ) : (
        <Text style={styles.meta} testID="no-phone">{t("stop.noPhone")}</Text>
      )}

      {outbox && onFail && !isDone(stop) ? (
        <>
          {onDeliver ? (
            <Pressable
              testID="delivered"
              accessibilityRole="button"
              accessibilityState={{ disabled: route.status !== "in_progress" }}
              disabled={route.status !== "in_progress"}
              onPress={onDeliver}
              style={({ pressed }) => [
                styles.primary,
                styles.deliver,
                route.status !== "in_progress" && styles.disabledSolid,
                pressed && styles.pressed,
              ]}
            >
              <Ionicons name="checkmark-circle" size={24} color={colors.onBrand} />
              <Text style={styles.primaryText}>{t("delivered.button")}</Text>
            </Pressable>
          ) : null}
          <Pressable
            testID="couldnt-deliver"
            accessibilityRole="button"
            accessibilityState={{ disabled: route.status !== "in_progress" }}
            disabled={route.status !== "in_progress"}
            onPress={onFail}
            style={({ pressed }) => [
              styles.secondary,
              styles.withIcon,
              styles.fail,
              route.status !== "in_progress" && styles.disabled,
              pressed && styles.pressed,
            ]}
          >
            <Ionicons
              name="close-circle-outline"
              size={22}
              color={route.status === "in_progress" ? colors.error : colors.textMuted}
            />
            <Text
              style={[
                styles.secondaryText,
                { color: route.status === "in_progress" ? colors.error : colors.textMuted },
              ]}
            >
              {t("failed.button")}
            </Text>
          </Pressable>
          {route.status !== "in_progress" ? (
            <Text style={styles.meta} testID="start-first">{t("failed.startFirst")}</Text>
          ) : null}
        </>
      ) : null}

      {stop.status === "delivered" ? (
        <Text style={styles.meta} testID="delivered-recorded">
          {t("delivered.recorded")}
          {view.stopSync.get(stop.id) === "waiting" ? ` · ${t("sync.chip")}` : ""}
        </Text>
      ) : null}

      {stop.status === "failed" && view.failureReasons.get(stop.id) ? (
        <Text style={styles.meta} testID="failed-reason">
          {t("failed.recorded", { reason: t(`reasons.${view.failureReasons.get(stop.id)}`) })}
          {view.stopSync.get(stop.id) === "waiting" ? ` · ${t("sync.chip")}` : ""}
        </Text>
      ) : null}

      {problem ? (
        <Text testID="stop-problem" style={styles.problem} accessibilityRole="alert">
          {problem}
        </Text>
      ) : null}

      <View style={[styles.card, stop.codAmountPaise > 0 && styles.cashCard]} testID="cash">
        <Text style={styles.label}>{t("stop.cash")}</Text>
        {stop.codAmountPaise > 0 ? (
          <Text style={styles.cash}>{formatRupees(stop.codAmountPaise)}</Text>
        ) : (
          <Text style={styles.value}>{t("stop.noCash")}</Text>
        )}
      </View>

      <View style={styles.card}>
        {stop.address ? (
          <Field label={t("stop.address")} value={[stop.address, stop.pincode].filter(Boolean).join(", ")} />
        ) : null}
        {stop.landmark ? <Field label={t("stop.landmark")} value={stop.landmark} /> : null}
        {stop.demoCode ? (
          <Field
            label={t("stop.demoCode")}
            value={t("stop.demoCodeValue", { code: stop.demoCode })}
          />
        ) : null}
        {window ? <Field label={t("stop.window")} value={window} /> : null}
        {stop.plannedArrivalS !== null ? (
          <Field label={t("stop.eta")} value={formatClock(t, stop.plannedArrivalS)} />
        ) : null}
        {stop.notes ? <Field label={t("stop.notes")} value={stop.notes} /> : null}
        <Field label={t("stop.items")} value={String(stop.demand)} />
        <Text style={styles.meta}>{t("stop.order", { ref: stop.externalRef })}</Text>
      </View>
    </ScrollView>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.field}>
      <Text style={styles.label}>{label}</Text>
      <Text style={styles.value}>{value}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.page },
  content: { padding: 16, gap: 12, paddingBottom: 32 },
  card: { backgroundColor: colors.card, borderRadius: 12, padding: 16, gap: 8 },
  cashCard: { backgroundColor: colors.warningBg, borderWidth: 1, borderColor: colors.warning },
  name: { fontSize: 24, fontWeight: "700", color: colors.text },
  meta: { fontSize: 15, color: colors.textMuted },
  field: { gap: 2 },
  label: { fontSize: 14, color: colors.textMuted, fontWeight: "500" },
  value: { fontSize: 17, color: colors.text },
  cash: { fontSize: 30, fontWeight: "700", color: colors.text },
  primary: {
    minHeight: TOUCH + 8,
    borderRadius: 10,
    backgroundColor: colors.brand,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 10,
  },
  primaryText: { color: colors.onBrand, fontSize: 20, fontWeight: "700" },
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
  withIcon: { flexDirection: "row", gap: 8 },
  secondaryText: { color: colors.brand, fontSize: 18, fontWeight: "600" },
  pressed: { opacity: 0.8 },
  problem: { color: colors.error, backgroundColor: colors.errorBg, padding: 12, borderRadius: 8 },
  missing: { alignItems: "center", justifyContent: "center", padding: 24, gap: 16 },
  fail: { borderColor: colors.error },
  disabled: { borderColor: colors.border },
  deliver: { backgroundColor: colors.success },
  disabledSolid: { backgroundColor: colors.textMuted },
  missingText: { fontSize: 18, color: colors.text, textAlign: "center" },
});
