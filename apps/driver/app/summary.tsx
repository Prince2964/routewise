import { Stack, useRouter } from "expo-router";
import { useTranslation } from "react-i18next";

import { EndOfDayScreen } from "../src/screens/EndOfDayScreen";

export default function SummaryRoute() {
  const router = useRouter();
  const { t } = useTranslation();
  return (
    <>
      <Stack.Screen options={{ title: t("summary.title") }} />
      <EndOfDayScreen onBack={() => (router.canGoBack() ? router.back() : router.replace("/"))} />
    </>
  );
}
