import { Pressable, StyleSheet, Text, View } from "react-native";
import { useTranslation } from "react-i18next";

import { setLanguage, type Language } from "../i18n";
import { colors } from "../theme";

/** हिंदी / English. Each label is in its own language, so a driver can always find theirs. */
export function LanguageSwitch() {
  const { t, i18n } = useTranslation();
  const current = i18n.language as Language;
  return (
    <View
      style={styles.row}
      accessibilityRole="radiogroup"
      accessibilityLabel={t("language.switchLabel")}
    >
      {(["hi", "en"] as const).map((lng) => {
        const selected = current === lng;
        return (
          <Pressable
            key={lng}
            testID={`language-${lng}`}
            accessibilityRole="radio"
            accessibilityState={{ selected }}
            onPress={() => void setLanguage(lng)}
            style={[styles.option, selected && styles.selected]}
          >
            <Text style={[styles.label, selected && styles.selectedLabel]}>
              {t(`language.${lng}`)}
            </Text>
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  row: {
    flexDirection: "row",
    alignSelf: "flex-end",
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    overflow: "hidden",
  },
  option: {
    paddingHorizontal: 16,
    minHeight: 44,
    justifyContent: "center",
    backgroundColor: colors.card,
  },
  selected: { backgroundColor: colors.brand },
  label: { fontSize: 16, color: colors.text },
  selectedLabel: { color: colors.onBrand, fontWeight: "600" },
});
