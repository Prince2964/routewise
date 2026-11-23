import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { useTranslation } from "react-i18next";

import { DeliveredScreen } from "../../../src/screens/DeliveredScreen";

export default function DeliveredRoute() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const { t } = useTranslation();
  return (
    <>
      <Stack.Screen options={{ title: t("delivered.button") }} />
      {/* Saved: back to the route list, where the stop now shows as delivered. */}
      <DeliveredScreen stopId={id} onDone={() => router.dismissTo("/")} />
    </>
  );
}
