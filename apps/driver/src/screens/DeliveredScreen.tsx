/**
 * Delivered (#16): a photo of the delivery, and the cash collected when the order has some due
 * (prefilled with the amount due: the driver only types when it's different). Saving puts it in
 * the outbox, photo included, and goes back to the route: the stop shows as delivered straight
 * away. The photo is uploaded when there's signal and deleted from the phone once the server
 * has the delivery. A photo taken here but not saved (back, retake) is deleted at once.
 *
 * The customer's code (when the customer has a phone, they got one by SMS when the route
 * started): with signal it's checked before saving, so a typo can be fixed ("Code didn't
 * match", 3 tries, then it's locked). Without signal it's saved as typed and checked when it
 * syncs. The driver can resend it, or record the delivery without one ("Customer has no
 * code"); either way the delivery is never refused, only marked not verified for dispatch.
 * When no code was sent (a route started before codes existed, or the text failed), nothing is
 * asked: the delivery saves as "No code", and the driver may have a code sent now.
 */
import Ionicons from "@expo/vector-icons/Ionicons";
import type { TFunction } from "i18next";
import { useEffect, useRef, useState } from "react";
import { Image, Linking, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { useTranslation } from "react-i18next";
import type { CodeCheck, CodeSent } from "@routewise/shared";

import { ApiRequestError } from "../api/client";
import { useAuth } from "../auth/AuthProvider";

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

/** What happened to the customer's code on this screen. */
type CodeState = "open" | "matched" | "locked" | "skipped";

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
  const { api } = useAuth();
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
  const [busy, setBusy] = useState<"camera" | "saving" | "resending" | null>(null);
  const [code, setCode] = useState("");
  const [codeState, setCodeState] = useState<CodeState>("open");
  const [codeNote, setCodeNote] = useState<string | null>(null);
  // A code sent from this screen, for a customer who had none.
  const [sentHere, setSentHere] = useState(false);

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
  // Only customers with a phone can get a code, and only ask when one was sent (the server says
  // so; a saved route from an older app version doesn't, so assume it was).
  const hasPhone = Boolean(stop.customerPhone);
  // A visitor's demo route (#146): invented customers with no phone, and the code is shown.
  const demoCode = stop.demoCode ?? null;
  const hasCode = (hasPhone && (stop.codeSent !== false || sentHere)) || demoCode !== null;

  /**
   * The code to save with the delivery, or "stop" when the driver must fix it first. With
   * signal it's checked now; without, it's saved as typed and the server checks it on sync.
   */
  async function codeToSave(): Promise<string | null | "stop"> {
    if (!hasCode || codeState === "skipped" || codeState === "locked") return null;
    if (codeState === "matched") return code;
    if (!code) {
      setProblem(t("delivered.codeNeeded"));
      return "stop";
    }
    if (!/^\d{4}$/.test(code)) {
      setProblem(t("delivered.codeInvalid"));
      return "stop";
    }
    let res: CodeCheck;
    try {
      res = await api.request<CodeCheck>(`/v1/driver/stops/${stopId}/check-code`, {
        method: "POST",
        body: { code },
      });
    } catch {
      return code; // no signal (or the server is busy): checked when it syncs
    }
    if (res.result === "matched") {
      setCodeState("matched");
      return code;
    }
    if (res.result === "wrong") {
      setProblem(t("delivered.codeWrong", { count: res.attemptsLeft }));
      return "stop";
    }
    if (res.result === "locked") {
      setCodeState("locked");
      setProblem(t("delivered.codeLocked"));
      return "stop"; // the next tap saves it without a code
    }
    return code; // not_sent: no code reached the customer; the server records that
  }

  async function resendCode() {
    setProblem(null);
    setCodeNote(null);
    setBusy("resending");
    try {
      await api.request<CodeSent>(`/v1/driver/stops/${stopId}/customer-code`, { method: "POST", body: {} });
      setCode("");
      setCodeState("open");
      setCodeNote(hasCode ? t("delivered.resent") : t("delivered.sentNow"));
      setSentHere(true);
    } catch (err) {
      setProblem(resendProblem(t, err));
    } finally {
      setBusy(null);
    }
  }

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
    const customerCode = await codeToSave();
    if (customerCode === "stop") return setBusy(null);
    try {
      await outbox.deliverStop(route, stop, photo, collected, customerCode);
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
        {t("today.stopOf", { n: stop.sequence, total: route.stops.length })} ·{" "}
        {stop.customerName ?? stop.externalRef}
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

      {hasPhone && !hasCode ? (
        <View style={styles.codeCard} testID="no-code-sent">
          <Text style={styles.meta}>{t("delivered.noCodeSent")}</Text>
          <Pressable
            testID="send-code"
            accessibilityRole="button"
            accessibilityState={{ disabled: busy !== null, busy: busy === "resending" }}
            disabled={busy !== null}
            onPress={() => void resendCode()}
          >
            <Text style={styles.link}>{busy === "resending" ? t("delivered.resending") : t("delivered.sendCode")}</Text>
          </Pressable>
        </View>
      ) : null}

      {hasCode ? (
        <View style={styles.codeCard} testID="code-section">
          <Text style={styles.label}>{t("delivered.codeLabel")}</Text>
          {codeState === "skipped" ? (
            <Text testID="code-skipped" style={styles.warning}>
              {t("delivered.noCodeWarning")}
            </Text>
          ) : (
            <>
              {demoCode ? (
                <View style={styles.demoCode} testID="demo-code">
                  <Text style={styles.demoCodeValue}>
                    {t("delivered.demoCode", { code: demoCode })}
                  </Text>
                  <Text style={styles.meta}>{t("delivered.demoCodeHint")}</Text>
                </View>
              ) : (
                <Text style={styles.meta}>{t("delivered.codeHint")}</Text>
              )}
              <TextInput
                testID="code-input"
                accessibilityLabel={t("delivered.codeLabel")}
                style={styles.codeInput}
                value={code}
                onChangeText={(v) => {
                  setCode(v.replace(/\D/g, "").slice(0, 4));
                  if (codeState === "matched") setCodeState("open");
                  setProblem(null);
                  setCodeNote(null);
                }}
                keyboardType="number-pad"
                inputMode="numeric"
                maxLength={4}
                editable={busy === null && codeState !== "locked"}
                autoComplete="off"
                importantForAutofill="no"
              />
              {codeState === "matched" ? (
                <Text testID="code-matched" style={styles.ok}>
                  {t("delivered.codeMatched")}
                </Text>
              ) : null}
            </>
          )}
          {codeNote ? (
            <Text testID="code-note" style={styles.meta} accessibilityLiveRegion="polite">
              {codeNote}
            </Text>
          ) : null}
          <View style={styles.codeActions}>
            {codeState === "open" && hasPhone ? (
              <Pressable
                testID="resend-code"
                accessibilityRole="button"
                accessibilityState={{ disabled: busy !== null, busy: busy === "resending" }}
                disabled={busy !== null}
                onPress={() => void resendCode()}
              >
                <Text style={styles.link}>{busy === "resending" ? t("delivered.resending") : t("delivered.resend")}</Text>
              </Pressable>
            ) : null}
            {codeState === "open" || codeState === "skipped" ? (
              <Pressable
                testID="no-code"
                accessibilityRole="button"
                disabled={busy !== null}
                onPress={() => {
                  setProblem(null);
                  setCodeNote(null);
                  setCodeState(codeState === "skipped" ? "open" : "skipped");
                }}
              >
                <Text style={styles.link}>{codeState === "skipped" ? t("delivered.useCode") : t("delivered.noCode")}</Text>
              </Pressable>
            ) : null}
          </View>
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

function resendProblem(t: TFunction, err: unknown): string {
  if (!(err instanceof ApiRequestError)) return t("delivered.resendFailed");
  switch (err.code) {
    case "code_sent_recently":
      return t("delivered.resendSoon", { seconds: err.retryAfterS ?? 60 });
    case "too_many_codes":
      return t("delivered.resendTooMany");
    case "no_customer_phone":
      return t("delivered.resendNoPhone");
    default:
      return t("delivered.resendFailed");
  }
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
  ok: { fontSize: 15, fontWeight: "600", color: colors.success },
  demoCode: {
    gap: 2,
    padding: 12,
    borderRadius: 10,
    backgroundColor: colors.warningBg,
  },
  demoCodeValue: { fontSize: 18, fontWeight: "700", color: colors.text },
  codeCard: {
    gap: 6,
    padding: 14,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  codeInput: {
    minHeight: TOUCH + 4,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    paddingHorizontal: 12,
    fontSize: 28,
    fontWeight: "700",
    letterSpacing: 12,
    color: colors.text,
    backgroundColor: colors.page,
  },
  codeActions: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", gap: 8 },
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
