// Placeholder home: today's route and stop details come in #15 PR 3.
import { Pressable, StyleSheet, Text, View } from "react-native";
import { useTranslation } from "react-i18next";

import { useAuth } from "../src/auth/AuthProvider";
import { LanguageSwitch } from "../src/components/LanguageSwitch";
import { colors, TOUCH } from "../src/theme";

export default function HomeScreen() {
  const { t } = useTranslation();
  const { state, logout } = useAuth();
  const name = state.status === "signedIn" ? state.session.user.name : "";
  return (
    <View style={styles.container}>
      <LanguageSwitch />
      <Text style={styles.title} accessibilityRole="header">
        {t("home.greeting", { name })}
      </Text>
      <Text style={styles.muted}>{t("home.placeholder")}</Text>
      <Pressable
        testID="logout"
        accessibilityRole="button"
        onPress={() => void logout()}
        style={styles.button}
      >
        <Text style={styles.buttonText}>{t("home.logout")}</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, padding: 20, gap: 12, backgroundColor: colors.page },
  title: { fontSize: 24, fontWeight: "600", color: colors.text },
  muted: { fontSize: 16, color: colors.textMuted },
  button: {
    minHeight: TOUCH,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.brand,
    alignItems: "center",
    justifyContent: "center",
    marginTop: 12,
  },
  buttonText: { color: colors.brand, fontSize: 18, fontWeight: "600" },
});
