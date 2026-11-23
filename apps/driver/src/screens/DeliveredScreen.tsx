/**
 * Delivered (#16): a photo of the delivery, and the cash collected when the order has some due
 * (prefilled with the amount due: the driver only types when it's different). Saving puts it in
 * the outbox, photo included, and goes back to the route: the stop shows as delivered straight
 * away. The photo is uploaded when there's signal and deleted from the phone once the server
 * has the delivery. A photo taken here but not saved (back, retake) is deleted at once.
 */
import Ionicons from "@expo/vector-icons/Ionicons";
import { useEffect, useRef, useState } from "react";
import { Image, Linking, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { useTranslation } from "react-i18next";

import { useOutbox, useRouteView } from "../outbox/OutboxProvider";
import { capturePhoto, deletePhoto, type CaptureResult } from "../photos";
import { colors, TOUCH } from "../theme";
import { formatRupees, isDone } from "../today/model";

/** "499", "1,250.5", "₹ 1250.50" -> paise; null if it isn't an amount. */
export function parseRupees(text: string): number | null {
  const clean = text.replace(/[₹,\s]/g, "");
  if (!/^\d{1,7}(\.\d{1,2})?$/.test(clean)) return null;
  const [whole, frac = ""] = clean.split(".");
  return Number(whole) * 100 + Number(frac.padEnd(2, "0"));
}

/** Paise -> what the field shows: "499", "1250.50". */
export function rupeesInput(paise: number): string {
  const rest = paise % 100;
  return rest ? `${Math.floor(paise / 100)}.${String(rest).padStart(2, "0")}` : String(paise / 100);
}

export function DeliveredScreen({
  stopId,
  onDone,
  capture = capturePhoto,
  discardPhoto = deletePhoto,
}: {
  stopId: string;
  onDone: () => void;
  capture?: () => Promise<CaptureResult>;
  discardPhoto?: (uri: string) => void;
}) {
  const { t } = useTranslation();
  const { route } = useRouteView();
  const outbox = useOutbox();
  const stop = route?.stops.find((s) => s.id === stopId) ?? null;
  const due = stop?.codAmountPaise ?? 0;
  const [photo, setPhoto] = useState<string | null>(null);
  const [cash, setCash] = useState(() => (due > 0 ? rupeesInput(due) : ""));
  // The route may arrive after the first render (saved copy, then the server): prefill then,
  // unless the driver has typed already.
  const typed = useRef(false);
  useEffect(() => {
    if (due > 0 && !typed.current) setCash(rupeesInput(due));
  }, [due]);
  const [problem, setProblem] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const [busy, setBusy] = useState<"camera" | "saving" | null>(null);

  // A photo that wasn't saved with a delivery is deleted when the screen closes.
  const pending = useRef<string | null>(null);
  pending.current = photo;
  const saved = useRef(false);
  const discard = useRef(discardPhoto);
  discard.current = discardPhoto;
  useEffect(
    () => () => {
      if (!saved.current && pending.current) discard.current(pending.current);
    },
    [],
  );

  if (!route || !stop || isDone(stop)) {
    return (
      <View style={[styles.page, styles.center]} testID="delivered-missing">
        <Text style={styles.label}>{t("stop.notFound")}</Text>
      </View>
    );
  }

  const collected = due > 0 ? parseRupees(cash) : null;
  const differs = due > 0 && collected !== null && collected !== due;

  async function takePhoto() {
    setProblem(null);
    setBusy("camera");
    const res = await capture();
    setBusy(null);
    if (res.kind === "ok") {
      if (photo) discardPhoto(photo); // a retake replaces it
      setPhoto(res.uri);
      setDenied(false);
    } else if (res.kind === "denied") {
      setDenied(true);
      setProblem(t("delivered.cameraDenied"));
    } else if (res.kind === "failed") {
      setProblem(t("delivered.cameraFailed"));
    }
  }

  async function save() {
    if (!route || !stop) return;
    if (!photo) return setProblem(t("delivered.photoNeeded"));
    if (due > 0 && !cash.trim()) return setProblem(t("delivered.cashNeeded"));
    if (due > 0 && collected === null) return setProblem(t("delivered.cashInvalid"));
    setProblem(null);
    setBusy("saving");
    try {
      await outbox.deliverStop(route, stop, photo, collected);
      saved.current = true;
      onDone();
    } catch {
      setProblem(t("errors.unknown"));
      setBusy(null);
    }
  }

  return (
    <ScrollView style={styles.page} contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
      <Text style={styles.title} accessibilityRole="header">{t("delivered.title")}</Text>
      <Text style={styles.meta}>
        {t("today.stopOf", { n: stop.sequence, total: route.stops.length })} · {stop.customerName ?? stop.externalRef}
      </Text>

      <Text style={styles.label}>{t("delivered.photoLabel")}</Text>
      {photo ? (
        <Image
          testID="delivered-photo"
          source={{ uri: photo }}
          style={styles.preview}
          accessibilityLabel={t("delivered.photoLabel")}
          resizeMode="cover"
        />
      ) : null}
      <Pressable
        testID="take-photo"
        accessibilityRole="button"
        accessibilityState={{ disabled: busy !== null, busy: busy === "camera" }}
        disabled={busy !== null}
        onPress={() => void takePhoto()}
        style={({ pressed }) => [styles.secondary, (pressed || busy === "camera") && styles.pressed]}
      >
        <Ionicons name="camera" size={24} color={colors.brand} />
        <Text style={styles.secondaryText}>{photo ? t("delivered.retake") : t("delivered.takePhoto")}</Text>
      </Pressable>
      {denied ? (
        <Pressable testID="open-settings" accessibilityRole="button" onPress={() => void Linking.openSettings()}>
          <Text style={styles.link}>{t("delivered.openSettings")}</Text>
        </Pressable>
      ) : null}

      {due > 0 ? (
        <View style={styles.cashCard} testID="cash-section">
          <Text style={styles.label}>{t("delivered.cashLabel")}</Text>
          <Text style={styles.meta}>{t("delivered.cashDue", { amount: formatRupees(due) })}</Text>
          <TextInput
            testID="cash-input"
            accessibilityLabel={t("delivered.cashLabel")}
            style={styles.cashInput}
            value={cash}
            onChangeText={(v) => {
              typed.current = true;
              setCash(v);
              setProblem(null);
            }}
            keyboardType="decimal-pad"
            inputMode="decimal"
            maxLength={12}
            editable={busy === null}
            selectTextOnFocus
          />
          {differs ? (
            <Text testID="cash-differs" style={styles.warning}>
              {t("delivered.cashDiffers", { amount: formatRupees(due) })}
            </Text>
          ) : null}
        </View>
      ) : null}

      {problem ? (
        <Text testID="delivered-problem" style={styles.problem} accessibilityRole="alert">
          {problem}
        </Text>
      ) : null}

      <Pressable
        testID="delivered-submit"
        accessibilityRole="button"
        accessibilityState={{ disabled: busy !== null, busy: busy === "saving" }}
        disabled={busy !== null}
        onPress={() => void save()}
        style={({ pressed }) => [styles.submit, (pressed || busy === "saving") && styles.pressed]}
      >
        <Text style={styles.submitText}>{busy === "saving" ? t("delivered.saving") : t("delivered.submit")}</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { flex: 1, backgroundColor: colors.page },
  content: { padding: 16, gap: 12, paddingBottom: 40 },
  center: { alignItems: "center", justifyContent: "center", padding: 24 },
  title: { fontSize: 22, fontWeight: "700", color: colors.text },
  meta: { fontSize: 15, color: colors.textMuted },
  label: { fontSize: 16, fontWeight: "500", color: colors.text, marginTop: 4 },
  preview: { width: "100%", aspectRatio: 4 / 3, borderRadius: 10, backgroundColor: colors.border },
  secondary: {
    flexDirection: "row",
    gap: 10,
    minHeight: TOUCH + 4,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: colors.brand,
    backgroundColor: colors.card,
    alignItems: "center",
    justifyContent: "center",
  },
  secondaryText: { color: colors.brand, fontSize: 18, fontWeight: "600" },
  link: { color: colors.brand, fontSize: 16, fontWeight: "600", textDecorationLine: "underline", padding: 4 },
  cashCard: {
    gap: 6,
    padding: 14,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: colors.warning,
    backgroundColor: colors.warningBg,
  },
  cashInput: {
    minHeight: TOUCH + 4,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    paddingHorizontal: 12,
    fontSize: 26,
    fontWeight: "700",
    color: colors.text,
    backgroundColor: colors.card,
  },
  warning: { fontSize: 15, color: colors.text },
  problem: { color: colors.error, backgroundColor: colors.errorBg, padding: 12, borderRadius: 8, fontSize: 15 },
  submit: {
    minHeight: TOUCH + 4,
    borderRadius: 10,
    backgroundColor: colors.success,
    alignItems: "center",
    justifyContent: "center",
    marginTop: 4,
  },
  submitText: { color: colors.onBrand, fontSize: 18, fontWeight: "700" },
  pressed: { opacity: 0.8 },
});
