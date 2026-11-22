import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useTranslation } from "react-i18next";

import { StopScreen } from "../../src/screens/StopScreen";
import { useToday } from "../../src/today/TodayProvider";

export default function StopRoute() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const { t } = useTranslation();
  const stop = useToday().data?.route?.stops.find((s) => s.id === id);
  return (
    <>
      <Stack.Screen options={{ title: stop ? t("stop.title", { n: stop.sequence }) : "" }} />
      <StopScreen stopId={id} onBack={() => (router.canGoBack() ? router.back() : router.replace("/"))} />
    </>
  );
}
