import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useTranslation } from "react-i18next";

import { useRouteView } from "../../../src/outbox/OutboxProvider";
import { StopScreen } from "../../../src/screens/StopScreen";

export default function StopRoute() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const { t } = useTranslation();
  const stop = useRouteView().route?.stops.find((s) => s.id === id);
  return (
    <>
      <Stack.Screen options={{ title: stop ? t("stop.title", { n: stop.sequence }) : "" }} />
      <StopScreen
        stopId={id}
        onBack={() => (router.canGoBack() ? router.back() : router.replace("/"))}
        onFail={() => router.push({ pathname: "/stop/[id]/failed", params: { id } })}
        onDeliver={() => router.push({ pathname: "/stop/[id]/delivered", params: { id } })}
      />
    </>
  );
}
