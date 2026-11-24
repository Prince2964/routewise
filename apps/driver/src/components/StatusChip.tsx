import Ionicons from "@expo/vector-icons/Ionicons";
import { StyleSheet, Text, View } from "react-native";
import { useTranslation } from "react-i18next";
import type { RouteStopStatus } from "@routewise/shared";

import { colors } from "../theme";

type Look = { fg: string; bg: string; icon: keyof typeof Ionicons.glyphMap };

/** Never colour alone: every status has an icon and a label too (sunlight, colour blindness). */
const LOOK: Record<RouteStopStatus, Look> = {
  pending: { fg: colors.textMuted, bg: colors.neutralBg, icon: "ellipse-outline" },
  arrived: { fg: colors.brand, bg: colors.brandSubtle, icon: "location" },
  delivered: { fg: colors.success, bg: colors.successBg, icon: "checkmark-circle" },
  failed: { fg: colors.error, bg: colors.errorBg, icon: "close-circle" },
  skipped: { fg: colors.neutral, bg: colors.neutralBg, icon: "play-skip-forward" },
  not_attempted: { fg: colors.warning, bg: colors.warningBg, icon: "time-outline" },
};

export function StatusChip({ status }: { status: RouteStopStatus }) {
  const { t } = useTranslation();
  const look = LOOK[status];
  return (
    <View style={[styles.chip, { backgroundColor: look.bg }]} testID={`status-${status}`}>
      <Ionicons name={look.icon} size={16} color={look.fg} accessibilityElementsHidden />
      <Text style={[styles.label, { color: look.fg }]}>{t(`status.${status}`)}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  chip: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 999,
    alignSelf: "flex-start",
  },
  label: { fontSize: 14, fontWeight: "600" },
});
