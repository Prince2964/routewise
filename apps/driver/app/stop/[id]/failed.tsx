import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useTranslation } from "react-i18next";

import { FailedScreen } from "../../../src/screens/FailedScreen";

export default function FailedRoute() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const { t } = useTranslation();
  return (
    <>
      <Stack.Screen options={{ title: t("failed.button") }} />
      {/* Saved: back to the route list, where the stop now shows as failed. */}
      <FailedScreen stopId={id} onDone={() => router.dismissTo("/")} />
    </>
  );
}
