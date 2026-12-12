/**
 * Today's route (#15): the stops in order with progress, pull to refresh, and the empty,
 * withdrawn and offline states. No map: Google Maps does the navigation (Navigate on a stop),
 * which keeps memory low on 2–3 GB phones.
 *
 * #16: Start route, and what's saved on the phone but not sent yet (the outbox): shown on the
 * route straight away, with "waiting to send" and anything the server refused.
 *
 * #60: "End of day" opens the summary and End route; an ended route shows without the
 * customers' details (the server leaves them out), and links to its summary.
 */
import Ionicons from "@expo/vector-icons/Ionicons";
import {
  ActivityIndicator,
  FlatList,
  Linking,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { DriverRoute, DriverStop } from "@routewise/shared";

import { useAuth } from "../auth/AuthProvider";
import { DevApiBanner } from "../components/DevApiBanner";
import { LanguageSwitch } from "../components/LanguageSwitch";
import type { StopSync } from "../outbox/overlay";
import { useOptionalOutbox, useRouteView } from "../outbox/OutboxProvider";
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
import { useTrackingProblem } from "../tracking/TrackingProvider";
import { errorText } from "./errors";
import { attentionText } from "./sync";

export function TodayScreen({
  onOpenStop,
  onOpenSummary,
}: {
  onOpenStop: (stopId: string) => void;
  onOpenSummary?: () => void;
}) {
  const today = useToday();
  const view = useRouteView();
  const route = view.route;
  const next = route ? nextStop(route) : null;

  return (
    <FlatList
      testID="today-list"
      style={styles.page}
      contentContainerStyle={styles.content}
      data={route?.stops ?? []}
      keyExtractor={(s) => s.id}
      renderItem={({ item }) => (
        <StopRow
          stop={item}
          isNext={item.id === next?.id}
          sync={view.stopSync.get(item.id) ?? null}
          onPress={() => onOpenStop(item.id)}
        />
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
          {route?.visitor ? <DemoStrip /> : null}
          <DevApiBanner />
          <Withdrawn />
          <LocationOff />
          <SyncStatus />
          <Outbox />
          {route ? (
            <Summary
              route={route}
              startWaiting={view.startWaiting}
              endWaiting={view.endWaiting}
              onOpenSummary={onOpenSummary}
            />
          ) : null}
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

/** The route is in progress but the phone can't share its location (#17). */
function LocationOff() {
  const { t } = useTranslation();
  const problem = useTrackingProblem();
  if (problem === "update") {
    // This build has no location service: nothing in Settings helps, only a newer app.
    return (
      <View style={[styles.banner, styles.warning]} testID="location-update" accessibilityRole="alert">
        <View style={styles.bannerTitleRow}>
          <Ionicons name="location" size={22} color={colors.warning} />
          <Text style={[styles.bannerTitle, { color: colors.warning }]}>{t("tracking.updateTitle")}</Text>
        </View>
        <Text style={styles.bannerBody}>{t("tracking.updateBody")}</Text>
      </View>
    );
  }
  if (problem !== "location") return null;
  return (
    <View style={[styles.banner, styles.warning]} testID="location-off" accessibilityRole="alert">
      <View style={styles.bannerTitleRow}>
        <Ionicons name="location" size={22} color={colors.warning} />
        <Text style={[styles.bannerTitle, { color: colors.warning }]}>{t("tracking.offTitle")}</Text>
      </View>
      <Text style={styles.bannerBody}>{t("tracking.offBody")}</Text>
      <Pressable
        testID="location-settings"
        accessibilityRole="button"
        onPress={() => void Linking.openSettings()}
        style={styles.bannerButton}
      >
        <Text style={styles.bannerButtonText}>{t("tracking.openSettings")}</Text>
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

/** What the phone hasn't sent yet, and anything the server refused (with a way to clear it). */
function Outbox() {
  const { t } = useTranslation();
  const outbox = useOptionalOutbox();
  const { error, data } = useToday();
  if (!outbox) return null;
  const stuck = new Set(outbox.stuck.map((a) => a.id));
  const waiting = outbox.actions.filter((a) => a.status === "queued" && !stuck.has(a.id)).length;
  // Refused, or stuck (still retried): each says why, and can be sent again now.
  const problems = outbox.actions.filter((a) => a.status === "needs_attention" || stuck.has(a.id));
  return (
    <>
      {problems.map((a) => (
        <View key={a.id} style={[styles.banner, styles.attention]} testID={`attention-${a.id}`} accessibilityRole="alert">
          <View style={styles.bannerTitleRow}>
            <Ionicons name="alert-circle" size={22} color={colors.error} />
            <Text style={[styles.bannerTitle, { color: colors.error }]}>
              {stuck.has(a.id) ? t("sync.stuckTitle") : t("sync.attentionTitle")}
            </Text>
          </View>
          <Text style={styles.bannerBody}>{attentionText(t, a, data?.route ?? null)}</Text>
          {stuck.has(a.id) ? <Text style={styles.bannerBody}>{t("sync.stuckHint")}</Text> : null}
          <View style={styles.bannerActions}>
            <Pressable
              testID={`retry-${a.id}`}
              accessibilityRole="button"
              onPress={() => void outbox.retry(a.id)}
              style={styles.bannerButton}
            >
              <Text style={styles.bannerButtonText}>{t("sync.retry")}</Text>
            </Pressable>
            {stuck.has(a.id) ? null : (
              <Pressable
                testID={`discard-${a.id}`}
                accessibilityRole="button"
                onPress={() => void outbox.discard(a.id)}
                style={styles.bannerButton}
              >
                <Text style={styles.bannerButtonText}>{t("sync.discard")}</Text>
              </Pressable>
            )}
          </View>
        </View>
      ))}
      {waiting > 0 ? (
        <View style={[styles.banner, styles.waiting]} testID="unsent" accessibilityLiveRegion="polite">
          <View style={styles.bannerTitleRow}>
            <Ionicons name="cloud-upload-outline" size={20} color={colors.warning} />
            <Text style={[styles.syncText, { color: colors.text }]}>
              {t("sync.waiting", { count: waiting })}
              {error?.code === "network" ? ` ${t("sync.waitingOffline")}` : ""}
            </Text>
          </View>
        </View>
      ) : null}
    </>
  );
}

function Summary({
  route,
  startWaiting,
  endWaiting,
  onOpenSummary,
}: {
  route: DriverRoute;
  startWaiting: boolean;
  endWaiting: boolean;
  onOpenSummary?: () => void;
}) {
  const { t } = useTranslation();
  const outbox = useOptionalOutbox();
  const [starting, setStarting] = useState(false);
  const { done, total } = progress(route);
  const pct = total ? done / total : 0;
  const canStart = route.status === "planned" && outbox !== null;
  return (
    <View style={styles.card} testID="summary">
      {/* "Today's route" is the screen header; the card starts with the van. */}
      <Text style={styles.title}>
        {route.vehicle.registrationNumber
          ? t("today.vehicle", { registration: route.vehicle.registrationNumber })
          : t("today.title")}
      </Text>
      {route.vehicle.vehicleType ? (
        <Text style={styles.meta}>{route.vehicle.vehicleType}</Text>
      ) : null}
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
      {canStart ? (
        <>
          <Pressable
            testID="start-route"
            accessibilityRole="button"
            accessibilityState={{ disabled: starting, busy: starting }}
            disabled={starting}
            onPress={async () => {
              setStarting(true);
              try {
                await outbox.startRoute(route);
              } finally {
                setStarting(false);
              }
            }}
            style={({ pressed }) => [styles.primaryButton, (pressed || starting) && styles.pressed]}
          >
            <Ionicons name="play" size={22} color={colors.onBrand} />
            <Text style={styles.primaryButtonText}>{starting ? t("route.starting") : t("route.start")}</Text>
          </Pressable>
          <Text style={styles.meta}>{t("route.startHint")}</Text>
        </>
      ) : route.status === "in_progress" ? (
        <Text style={styles.onRoad} testID="on-the-road">
          {t("route.inProgress")}
          {startWaiting ? ` · ${t("sync.chip")}` : ""}
        </Text>
      ) : route.status === "completed" ? (
        <Text style={styles.ended} testID="route-ended">
          {endWaiting ? t("route.endedWaiting") : t("route.ended")}
        </Text>
      ) : null}
      {onOpenSummary && route.status !== "planned" ? (
        <Pressable
          testID="open-summary"
          accessibilityRole="button"
          onPress={onOpenSummary}
          style={({ pressed }) => [styles.secondaryButton, styles.withIcon, pressed && styles.pressed]}
        >
          <Ionicons
            name={route.status === "completed" ? "document-text-outline" : "flag-outline"}
            size={20}
            color={colors.brand}
          />
          <Text style={styles.secondaryButtonText}>
            {route.status === "completed" ? t("route.seeSummary") : t("route.endOfDay")}
          </Text>
        </Pressable>
      ) : null}
    </View>
  );
}

function StopRow({
  stop,
  isNext,
  sync,
  onPress,
}: {
  stop: DriverStop;
  isNext: boolean;
  sync: StopSync | null;
  onPress: () => void;
}) {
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
        {stop.address ? (
          <Text style={styles.address} numberOfLines={2}>
            {stop.address}
          </Text>
        ) : null}
        {stop.landmark ? (
          <Text style={styles.landmark} numberOfLines={1}>
            {stop.landmark}
          </Text>
        ) : null}
        <View style={styles.rowMeta}>
          {stop.plannedArrivalS !== null ? (
            <Text style={styles.eta}>{t("today.eta", { time: formatClock(t, stop.plannedArrivalS) })}</Text>
          ) : null}
          {window ? <Text style={styles.window}>{window}</Text> : null}
        </View>
        <View style={styles.rowChips}>
          <StatusChip status={stop.status} />
          {sync ? (
            <View
              style={[styles.syncChip, sync === "needs_attention" && styles.syncChipBad]}
              testID={`sync-${stop.sequence}`}
            >
              <Ionicons
                name={sync === "waiting" ? "cloud-upload-outline" : "alert-circle"}
                size={16}
                color={sync === "waiting" ? colors.warning : colors.error}
              />
              <Text style={[styles.syncChipText, sync === "needs_attention" && { color: colors.error }]}>
                {sync === "waiting" ? t("sync.chip") : t("sync.attentionChip")}
              </Text>
            </View>
          ) : null}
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
  const outbox = useOptionalOutbox();
  const unsent = outbox?.unsent ?? 0;
  const name = state.status === "signedIn" ? state.session.user.name : "";
  return (
    <View style={styles.account}>
      <Text style={styles.meta}>{t("account.signedInAs", { name })}</Text>
      <LanguageSwitch />
      {/* Signing out would lose what the phone hasn't sent: blocked until it has. */}
      {unsent > 0 ? (
        <Text style={styles.blocked} testID="logout-blocked" accessibilityLiveRegion="polite">
          {t("account.unsent", { count: unsent })}
        </Text>
      ) : null}
      <Pressable
        testID="logout"
        accessibilityRole="button"
        accessibilityState={{ disabled: unsent > 0 }}
        disabled={unsent > 0}
        onPress={() => void logout()}
        style={({ pressed }) => [
          styles.secondaryButton,
          unsent > 0 && styles.disabledButton,
          pressed && styles.pressed,
        ]}
      >
        <Text style={[styles.secondaryButtonText, unsent > 0 && { color: colors.textMuted }]}>
          {t("account.logout")}
        </Text>
      </Pressable>
    </View>
  );
}

/** A visitor's demo route (#146): say plainly that nothing here is real. */
function DemoStrip() {
  const { t } = useTranslation();
  return (
    <View style={styles.demoStrip} testID="demo-strip" accessibilityRole="summary">
      <Text style={styles.demoStripText}>{t("today.demoStrip")}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  demoStrip: {
    padding: 12,
    borderRadius: 10,
    backgroundColor: colors.warningBg,
  },
  demoStripText: { fontSize: 15, color: colors.text },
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
  bannerActions: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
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
  attention: { backgroundColor: colors.errorBg, borderWidth: 1, borderColor: colors.error },
  waiting: { backgroundColor: colors.warningBg },
  primaryButton: {
    minHeight: TOUCH + 4,
    borderRadius: 10,
    backgroundColor: colors.brand,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    marginTop: 10,
  },
  primaryButtonText: { color: colors.onBrand, fontSize: 19, fontWeight: "700" },
  onRoad: { fontSize: 15, fontWeight: "600", color: colors.brand, marginTop: 6 },
  ended: { fontSize: 15, fontWeight: "600", color: colors.success, marginTop: 6 },
  withIcon: { flexDirection: "row", gap: 8, marginTop: 10 },
  syncChip: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 999,
    backgroundColor: colors.warningBg,
  },
  syncChipBad: { backgroundColor: colors.errorBg },
  syncChipText: { fontSize: 14, fontWeight: "600", color: colors.warning },
  blocked: { fontSize: 15, color: colors.error },
  disabledButton: { borderColor: colors.border },
});
