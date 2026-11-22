/**
 * Today's route (#15): the stops in order with progress, pull to refresh, and the empty,
 * withdrawn and offline states. No map: Google Maps does the navigation (Navigate on a stop),
 * which keeps memory low on 2–3 GB phones.
 */
import Ionicons from "@expo/vector-icons/Ionicons";
import {
  ActivityIndicator,
  FlatList,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useTranslation } from "react-i18next";
import type { DriverRoute, DriverStop } from "@routewise/shared";

import { useAuth } from "../auth/AuthProvider";
import { LanguageSwitch } from "../components/LanguageSwitch";
import { StatusChip } from "../components/StatusChip";
import { colors, TOUCH } from "../theme";
import {
  formatClock,
  formatDeviceTime,
  formatRupees,
  formatWindow,
  isDone,
  nextStop,
  progress,
} from "../today/model";
import { useToday } from "../today/TodayProvider";
import { errorText } from "./errors";

export function TodayScreen({ onOpenStop }: { onOpenStop: (stopId: string) => void }) {
  const today = useToday();
  const route = today.data?.route ?? null;
  const next = route ? nextStop(route) : null;

  return (
    <FlatList
      testID="today-list"
      style={styles.page}
      contentContainerStyle={styles.content}
      data={route?.stops ?? []}
      keyExtractor={(s) => s.id}
      renderItem={({ item }) => (
        <StopRow stop={item} isNext={item.id === next?.id} onPress={() => onOpenStop(item.id)} />
      )}
      ItemSeparatorComponent={() => <View style={styles.gap} />}
      refreshControl={
        <RefreshControl
          // Only for the driver's own pull: automatic refreshes show "Checking for changes…".
          refreshing={today.pulling}
          onRefresh={() => void today.refresh()}
          colors={[colors.brand]}
          tintColor={colors.brand}
        />
      }
      ListHeaderComponent={
        <View style={styles.header}>
          <Withdrawn />
          <SyncStatus />
          {route ? <Summary route={route} /> : null}
        </View>
      }
      ListEmptyComponent={<Empty />}
      ListFooterComponent={<Account />}
    />
  );
}

function Withdrawn() {
  const { t } = useTranslation();
  const { withdrawn, data, dismissWithdrawn } = useToday();
  if (!withdrawn) return null;
  const replaced = data?.route != null;
  return (
    <View style={[styles.banner, styles.warning]} testID="withdrawn" accessibilityRole="alert">
      <View style={styles.bannerTitleRow}>
        <Ionicons name="alert-circle" size={22} color={colors.warning} />
        <Text style={[styles.bannerTitle, { color: colors.warning }]}>{t("today.withdrawnTitle")}</Text>
      </View>
      <Text style={styles.bannerBody}>
        {t("today.withdrawnBody", { registration: withdrawn.vehicle.registrationNumber ?? "" })}
      </Text>
      {replaced ? <Text style={styles.bannerBody}>{t("today.withdrawnReplaced")}</Text> : null}
      <Pressable
        testID="withdrawn-dismiss"
        accessibilityRole="button"
        onPress={dismissWithdrawn}
        style={styles.bannerButton}
      >
        <Text style={styles.bannerButtonText}>{t("today.dismiss")}</Text>
      </Pressable>
    </View>
  );
}

/** "Updated 9:42 AM", or "Offline. Showing the route from 9:42 AM." when a refresh failed. */
function SyncStatus() {
  const { t } = useTranslation();
  const { error, updatedAt, data, refreshing } = useToday();
  if (error && data && updatedAt) {
    return (
      <View style={[styles.banner, styles.offline]} testID="offline" accessibilityLiveRegion="polite">
        <View style={styles.bannerTitleRow}>
          <Ionicons name="cloud-offline" size={20} color={colors.error} />
          <Text style={[styles.syncText, { color: colors.error }]}>
            {error.code === "network"
              ? t("today.offlineSince", { time: formatDeviceTime(t, updatedAt) })
              : errorText(t, error)}
          </Text>
        </View>
      </View>
    );
  }
  if (!updatedAt) return null;
  return (
    <Text style={styles.updated} testID="updated-at">
      {refreshing ? t("today.refreshing") : t("today.updatedAt", { time: formatDeviceTime(t, updatedAt) })}
    </Text>
  );
}

function Summary({ route }: { route: DriverRoute }) {
  const { t } = useTranslation();
  const { done, total } = progress(route);
  const pct = total ? done / total : 0;
  return (
    <View style={styles.card} testID="summary">
      {/* "Today's route" is the screen header; the card starts with the van. */}
      <Text style={styles.title}>
        {route.vehicle.registrationNumber
          ? t("today.vehicle", { registration: route.vehicle.registrationNumber })
          : t("today.title")}
      </Text>
      {route.vehicle.vehicleType ? <Text style={styles.meta}>{route.vehicle.vehicleType}</Text> : null}
      <Text style={styles.meta}>
        {[
          t("today.depot", { depot: route.depot.name }),
          route.plannedStartS !== null && t("today.start", { time: formatClock(t, route.plannedStartS) }),
        ]
          .filter(Boolean)
          .join(" · ")}
      </Text>
      <Text style={styles.progressText} testID="progress">{t("today.progress", { done, total })}</Text>
      <View
        style={styles.bar}
        accessibilityRole="progressbar"
        accessibilityValue={{ min: 0, max: total, now: done }}
      >
        <View style={[styles.barFill, { width: `${Math.round(pct * 100)}%` }]} />
      </View>
    </View>
  );
}

function StopRow({ stop, isNext, onPress }: { stop: DriverStop; isNext: boolean; onPress: () => void }) {
  const { t } = useTranslation();
  const done = isDone(stop);
  const window = formatWindow(t, stop.timeWindowStartS, stop.timeWindowEndS);
  return (
    <Pressable
      testID={`stop-${stop.sequence}`}
      accessibilityRole="button"
      onPress={onPress}
      style={({ pressed }) => [styles.row, isNext && styles.rowNext, done && styles.rowDone, pressed && styles.pressed]}
    >
      <View style={[styles.seq, isNext ? styles.seqNext : done ? styles.seqDone : null]}>
        <Text style={[styles.seqText, (isNext || done) && styles.seqTextOn]}>{stop.sequence}</Text>
      </View>
      <View style={styles.rowBody}>
        <View style={styles.rowTop}>
          <Text style={styles.name} numberOfLines={1}>
            {stop.customerName ?? stop.externalRef}
          </Text>
          {isNext ? <Text style={styles.nextLabel}>{t("today.next")}</Text> : null}
        </View>
        <Text style={styles.address} numberOfLines={2}>{stop.address}</Text>
        {stop.landmark ? <Text style={styles.landmark} numberOfLines={1}>{stop.landmark}</Text> : null}
        <View style={styles.rowMeta}>
          {stop.plannedArrivalS !== null ? (
            <Text style={styles.eta}>{t("today.eta", { time: formatClock(t, stop.plannedArrivalS) })}</Text>
          ) : null}
          {window ? <Text style={styles.window}>{window}</Text> : null}
        </View>
        <View style={styles.rowChips}>
          <StatusChip status={stop.status} />
          {stop.codAmountPaise > 0 ? (
            <View style={styles.cod} testID={`cod-${stop.sequence}`}>
              <Ionicons name="cash-outline" size={16} color={colors.warning} />
              <Text style={styles.codText}>{t("today.cod", { amount: formatRupees(stop.codAmountPaise) })}</Text>
            </View>
          ) : null}
        </View>
      </View>
      <Ionicons name="chevron-forward" size={22} color={colors.textMuted} />
    </Pressable>
  );
}

function Empty() {
  const { t } = useTranslation();
  const { loading, data, error, refresh, refreshing } = useToday();
  if (loading) {
    return (
      <View style={styles.center} testID="today-loading">
        <ActivityIndicator size="large" color={colors.brand} />
      </View>
    );
  }
  const failed = !data && error;
  return (
    <View style={[styles.card, styles.empty]} testID={failed ? "today-error" : "today-empty"}>
      <Ionicons
        name={failed ? "cloud-offline-outline" : "calendar-clear-outline"}
        size={40}
        color={colors.textMuted}
      />
      <Text style={styles.emptyTitle}>{failed ? errorText(t, error) : t("today.emptyTitle")}</Text>
      {!failed ? <Text style={styles.emptyBody}>{t("today.emptyBody")}</Text> : null}
      <Pressable
        testID="check-again"
        accessibilityRole="button"
        disabled={refreshing}
        onPress={() => void refresh()}
        style={({ pressed }) => [styles.secondaryButton, pressed && styles.pressed]}
      >
        {refreshing ? (
          <ActivityIndicator color={colors.brand} />
        ) : (
          <Text style={styles.secondaryButtonText}>{t("today.checkAgain")}</Text>
        )}
      </Pressable>
    </View>
  );
}

function Account() {
  const { t } = useTranslation();
  const { state, logout } = useAuth();
  const name = state.status === "signedIn" ? state.session.user.name : "";
  return (
    <View style={styles.account}>
      <Text style={styles.meta}>{t("account.signedInAs", { name })}</Text>
      <LanguageSwitch />
      <Pressable
        testID="logout"
        accessibilityRole="button"
        onPress={() => void logout()}
        style={({ pressed }) => [styles.secondaryButton, pressed && styles.pressed]}
      >
        <Text style={styles.secondaryButtonText}>{t("account.logout")}</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.page },
  content: { padding: 16, paddingBottom: 32 },
  header: { gap: 12, marginBottom: 12 },
  gap: { height: 10 },
  card: { backgroundColor: colors.card, borderRadius: 12, padding: 16, gap: 6 },
  title: { fontSize: 22, fontWeight: "700", color: colors.text },
  meta: { fontSize: 15, color: colors.textMuted },
  progressText: { fontSize: 17, fontWeight: "600", color: colors.text, marginTop: 6 },
  bar: { height: 10, borderRadius: 5, backgroundColor: colors.neutralBg, overflow: "hidden" },
  barFill: { height: 10, backgroundColor: colors.brand },
  updated: { fontSize: 14, color: colors.textMuted },
  banner: { borderRadius: 12, padding: 14, gap: 8 },
  warning: { backgroundColor: colors.warningBg, borderWidth: 1, borderColor: colors.warning },
  offline: { backgroundColor: colors.errorBg },
  bannerTitleRow: { flexDirection: "row", alignItems: "center", gap: 8 },
  bannerTitle: { fontSize: 18, fontWeight: "700", flexShrink: 1 },
  bannerBody: { fontSize: 15, color: colors.text },
  bannerButton: {
    minHeight: 44,
    alignSelf: "flex-start",
    justifyContent: "center",
    paddingHorizontal: 16,
    borderRadius: 8,
    backgroundColor: colors.card,
  },
  bannerButtonText: { fontSize: 16, fontWeight: "600", color: colors.text },
  syncText: { fontSize: 15, flexShrink: 1 },
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    backgroundColor: colors.card,
    borderRadius: 12,
    padding: 14,
    minHeight: TOUCH + 20,
  },
  rowNext: { borderWidth: 2, borderColor: colors.brand },
  rowDone: { opacity: 0.7 },
  pressed: { opacity: 0.75 },
  seq: {
    width: 36,
    height: 36,
    borderRadius: 18,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.neutralBg,
  },
  seqNext: { backgroundColor: colors.brand },
  seqDone: { backgroundColor: colors.neutral },
  seqText: { fontSize: 16, fontWeight: "700", color: colors.text },
  seqTextOn: { color: colors.onBrand },
  rowBody: { flex: 1, gap: 3 },
  rowTop: { flexDirection: "row", alignItems: "center", gap: 8 },
  name: { fontSize: 17, fontWeight: "600", color: colors.text, flexShrink: 1 },
  nextLabel: {
    fontSize: 13,
    fontWeight: "700",
    color: colors.onBrand,
    backgroundColor: colors.brand,
    paddingHorizontal: 6,
    paddingVertical: 2,
    borderRadius: 4,
    overflow: "hidden",
  },
  address: { fontSize: 15, color: colors.text },
  landmark: { fontSize: 14, color: colors.textMuted },
  rowMeta: { flexDirection: "row", flexWrap: "wrap", gap: 10 },
  eta: { fontSize: 14, fontWeight: "600", color: colors.text },
  window: { fontSize: 14, color: colors.textMuted },
  rowChips: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 4 },
  cod: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 999,
    backgroundColor: colors.warningBg,
  },
  codText: { fontSize: 14, fontWeight: "600", color: colors.warning },
  center: { paddingVertical: 48, alignItems: "center" },
  empty: { alignItems: "center", paddingVertical: 28, gap: 10 },
  emptyTitle: { fontSize: 18, fontWeight: "600", color: colors.text, textAlign: "center" },
  emptyBody: { fontSize: 15, color: colors.textMuted, textAlign: "center" },
  secondaryButton: {
    minHeight: TOUCH,
    alignSelf: "stretch",
    alignItems: "center",
    justifyContent: "center",
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.brand,
    paddingHorizontal: 16,
    backgroundColor: colors.card,
  },
  secondaryButtonText: { fontSize: 17, fontWeight: "600", color: colors.brand },
  account: { gap: 12, marginTop: 24 },
});
