import { useEffect, useState } from "react";
import { StyleSheet, Text, View } from "react-native";
import type { HealthResponse } from "@routewise/shared";

const API_URL = process.env.EXPO_PUBLIC_API_URL ?? "http://localhost:8000";

export default function TodayScreen() {
  const [apiStatus, setApiStatus] = useState("checking…");

  useEffect(() => {
    fetch(`${API_URL}/health`)
      .then((res) => res.json() as Promise<HealthResponse>)
      .then((body) => setApiStatus(`${body.status} (v${body.version})`))
      .catch(() => setApiStatus("unreachable"));
  }, []);

  return (
    <View style={styles.container}>
      <Text style={styles.title}>Today's route</Text>
      <Text style={styles.muted}>No stops assigned yet.</Text>
      <Text style={styles.muted}>API: {apiStatus}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, padding: 24, gap: 8 },
  title: { fontSize: 24, fontWeight: "600" },
  muted: { color: "#666" },
});
