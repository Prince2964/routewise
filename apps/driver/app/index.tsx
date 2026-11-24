import { Stack, useRouter } from "expo-router";
import { useTranslation } from "react-i18next";

import { TodayScreen } from "../src/screens/TodayScreen";

export default function TodayRoute() {
  const router = useRouter();
  const { t } = useTranslation();
  return (
    <>
      <Stack.Screen options={{ title: t("today.title") }} />
      <TodayScreen
        onOpenStop={(id) => router.push({ pathname: "/stop/[id]", params: { id } })}
        onOpenSummary={() => router.push("/summary")}
      />
    </>
  );
}
