/**
 * Couldn't deliver (#16): why, from a fixed list ("other" needs a note). Saving puts it in the
 * outbox (on the phone first, sent when there's signal) and goes back to the route: the stop
 * shows as failed straight away. Location is attached if the phone has it within 3 s; it never
 * holds this up.
 */
import Ionicons from "@expo/vector-icons/Ionicons";
import { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from "react-native";
import { useTranslation } from "react-i18next";
import { FAILURE_REASONS, type FailureReason } from "@routewise/shared";

import { useOutbox, useRouteView } from "../outbox/OutboxProvider";
import { colors, TOUCH } from "../theme";

export const NOTE_MAX = 500;

export function FailedScreen({ stopId, onDone }: { stopId: string; onDone: () => void }) {
  const { t } = useTranslation();
  const { route } = useRouteView();
  const outbox = useOutbox();
  const [reason, setReason] = useState<FailureReason | null>(null);
  const [note, setNote] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const stop = route?.stops.find((s) => s.id === stopId) ?? null;

  if (!route || !stop) {
    return (
      <View style={[styles.page, styles.center]} testID="failed-missing">
        <Text style={styles.label}>{t("stop.notFound")}</Text>
      </View>
    );
  }

  async function save() {
    if (!route || !stop) return;
    if (!reason) return setProblem(t("failed.chooseReason"));
    if (reason === "other" && !note.trim()) return setProblem(t("failed.needNote"));
    setProblem(null);
    setSaving(true);
    try {
      await outbox.failStop(route, stop, reason, note);
      onDone();
    } catch {
      setProblem(t("errors.unknown"));
      setSaving(false);
    }
  }

  return (
    <ScrollView style={styles.page} contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
      <Text style={styles.title} accessibilityRole="header">{t("failed.title")}</Text>
      <Text style={styles.meta}>{t("today.stopOf", { n: stop.sequence, total: route.stops.length })} · {stop.customerName ?? stop.externalRef}</Text>

      <View accessibilityRole="radiogroup" style={styles.options}>
        {FAILURE_REASONS.map((r) => {
          const selected = reason === r;
          return (
            <Pressable
              key={r}
              testID={`reason-${r}`}
              accessibilityRole="radio"
              accessibilityState={{ selected }}
              onPress={() => {
                setReason(r);
                setProblem(null);
              }}
              style={[styles.option, selected && styles.optionSelected]}
            >
              <Ionicons
                name={selected ? "radio-button-on" : "radio-button-off"}
                size={24}
                color={selected ? colors.brand : colors.textMuted}
              />
              <Text style={styles.optionText}>{t(`reasons.${r}`)}</Text>
            </Pressable>
          );
        })}
      </View>

      <Text style={styles.label}>{reason === "other" ? t("failed.noteRequired") : t("failed.noteLabel")}</Text>
      <TextInput
        testID="failed-note"
        accessibilityLabel={reason === "other" ? t("failed.noteRequired") : t("failed.noteLabel")}
        style={styles.note}
        value={note}
        onChangeText={setNote}
        placeholder={t("failed.notePlaceholder")}
        multiline
        maxLength={NOTE_MAX}
        textAlignVertical="top"
        editable={!saving}
      />
      <Text style={styles.count}>{t("failed.noteCount", { count: note.length })}</Text>

      {problem ? (
        <Text testID="failed-problem" style={styles.problem} accessibilityRole="alert">
          {problem}
        </Text>
      ) : null}

      <Pressable
        testID="failed-submit"
        accessibilityRole="button"
        accessibilityState={{ disabled: saving, busy: saving }}
        disabled={saving}
        onPress={() => void save()}
        style={({ pressed }) => [styles.submit, (pressed || saving) && styles.pressed]}
      >
        <Text style={styles.submitText}>{saving ? t("failed.saving") : t("failed.submit")}</Text>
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
  options: { gap: 8 },
  option: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    minHeight: TOUCH + 4,
    paddingHorizontal: 14,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
  },
  optionSelected: { borderColor: colors.brand, borderWidth: 2, backgroundColor: colors.brandSubtle },
  optionText: { fontSize: 18, color: colors.text, flexShrink: 1 },
  label: { fontSize: 16, fontWeight: "500", color: colors.text, marginTop: 4 },
  note: {
    minHeight: 96,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    padding: 12,
    fontSize: 17,
    color: colors.text,
    backgroundColor: colors.card,
  },
  count: { fontSize: 13, color: colors.textMuted, alignSelf: "flex-end" },
  problem: { color: colors.error, backgroundColor: colors.errorBg, padding: 12, borderRadius: 8, fontSize: 15 },
  submit: {
    minHeight: TOUCH + 4,
    borderRadius: 10,
    backgroundColor: colors.error,
    alignItems: "center",
    justifyContent: "center",
    marginTop: 4,
  },
  submitText: { color: colors.onBrand, fontSize: 18, fontWeight: "700" },
  pressed: { opacity: 0.8 },
});
