import "../src/i18n";

import { useEffect } from "react";
import { ActivityIndicator, View } from "react-native";
import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { useTranslation } from "react-i18next";

import { AuthProvider, useAuth } from "../src/auth/AuthProvider";
import { restoreLanguage } from "../src/i18n";
import { colors } from "../src/theme";
import { OutboxProvider } from "../src/outbox/OutboxProvider";
import { TodayProvider } from "../src/today/TodayProvider";

function Screens() {
  const { state } = useAuth();
  const { t } = useTranslation();
  if (state.status === "loading") {
    return (
      <View style={{ flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: colors.page }}>
        <ActivityIndicator color={colors.brand} size="large" />
      </View>
    );
  }
  const signedIn = state.status === "signedIn";
  const stack = (
    <Stack screenOptions={{ title: t("app.title") }}>
      <Stack.Protected guard={signedIn}>
        <Stack.Screen name="index" />
        <Stack.Screen name="stop/[id]/index" />
        <Stack.Screen name="stop/[id]/failed" />
        <Stack.Screen name="summary" />
      </Stack.Protected>
      <Stack.Protected guard={!signedIn}>
        <Stack.Screen name="login" options={{ headerShown: false }} />
      </Stack.Protected>
    </Stack>
  );
  // Today's route and the outbox belong to one login: a new sign-in starts from scratch (the
  // outbox's rows stay on the phone, per driver, until sent).
  return signedIn ? (
    <TodayProvider key={state.session.user.id}>
      <OutboxProvider>{stack}</OutboxProvider>
    </TodayProvider>
  ) : (
    stack
  );
}

export default function RootLayout() {
  useEffect(() => {
    void restoreLanguage();
  }, []);
  return (
    <SafeAreaProvider>
      <AuthProvider>
        <Screens />
        <StatusBar style="dark" />
      </AuthProvider>
    </SafeAreaProvider>
  );
}
