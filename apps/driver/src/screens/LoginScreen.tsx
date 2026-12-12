/**
 * Phone + 6-digit code (#15). Step 1 asks for the number and requests a code; step 2 takes the
 * code, with "Resend" locked for the cooldown the API returns (`retryAfterS`).
 *
 * The API answers a code request the same way whether or not the number is a driver's, so a
 * wrong number only shows up as a wrong code.
 */
import { useEffect, useState } from "react";
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import { useTranslation } from "react-i18next";

import { ApiRequestError } from "../api/client";
import { useAuth } from "../auth/AuthProvider";
import { formatPhone, toE164 } from "../auth/phone";
import { LanguageSwitch } from "../components/LanguageSwitch";
import { colors, TOUCH } from "../theme";
import { errorText } from "./errors";
import { useCountdown } from "./useCountdown";

export const CODE_LENGTH = 6;
const CODE_RE = new RegExp(`^\\d{${CODE_LENGTH}}$`);

export function LoginScreen() {
  const { t } = useTranslation();
  const { requestOtp, verifyOtp, demoDriverAvailable, startDemoDriver, state } = useAuth();

  const [phoneInput, setPhoneInput] = useState("");
  const [phone, setPhone] = useState<string | null>(null); // E.164, once a code was sent
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(
    state.status === "signedOut" && state.expired ? t("errors.session_expired") : null,
  );
  const [notice, setNotice] = useState<string | null>(null);
  const [resendAt, setResendAt] = useState<number | null>(null);
  const resendIn = useCountdown(resendAt);
  // "Try the driver app" (#146): only when the API offers it (the public demo).
  const [demoOffered, setDemoOffered] = useState(false);
  useEffect(() => {
    let live = true;
    void demoDriverAvailable().then((ok) => live && setDemoOffered(ok));
    return () => {
      live = false;
    };
  }, [demoDriverAvailable]);

  async function tryDemo() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await startDemoDriver();
      // On success this screen unmounts (the layout switches to the app); leave `busy` on.
    } catch (e) {
      setError(errorText(t, e));
      setBusy(false);
    }
  }

  async function sendCode(to: string, resend = false) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await requestOtp(to);
      setPhone(to);
      setResendAt(Date.now() + res.retryAfterS * 1000);
      if (resend) setNotice(t("login.codeResent"));
    } catch (e) {
      if (e instanceof ApiRequestError && e.code === "too_many_requests" && e.retryAfterS) {
        setResendAt(Date.now() + e.retryAfterS * 1000);
      }
      setError(errorText(t, e));
    } finally {
      setBusy(false);
    }
  }

  function submitPhone() {
    const e164 = toE164(phoneInput);
    if (!e164) {
      setError(t("errors.phoneInvalid"));
      return;
    }
    void sendCode(e164);
  }

  async function submitCode(value: string) {
    if (!phone) return;
    if (!CODE_RE.test(value)) {
      setError(t("errors.codeInvalid"));
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await verifyOtp(phone, value);
    } catch (e) {
      setError(errorText(t, e));
      setCode("");
      setBusy(false);
    }
    // On success this screen unmounts (the layout switches to the app); leave `busy` on.
  }

  function onCodeChange(text: string) {
    const digits = text.replace(/\D/g, "").slice(0, CODE_LENGTH);
    setCode(digits);
    if (digits.length === CODE_LENGTH && !busy) void submitCode(digits);
  }

  function changeNumber() {
    setPhone(null);
    setCode("");
    setError(null);
    setNotice(null);
    setResendAt(null);
  }

  return (
    <SafeAreaView style={styles.safe}>
      <KeyboardAvoidingView
        style={styles.flex}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <LanguageSwitch />
          <Text style={styles.brand}>{t("app.title")}</Text>

          {phone === null ? (
            <>
              <View style={styles.card}>
                <Text style={styles.title} accessibilityRole="header">
                  {t("login.title")}
                </Text>
                <Text style={styles.label}>{t("login.phoneLabel")}</Text>
                <View style={styles.phoneRow}>
                  <Text style={styles.prefix}>+91</Text>
                  <TextInput
                    testID="phone-input"
                    accessibilityLabel={t("login.phoneLabel")}
                    style={[styles.input, styles.flex]}
                    value={phoneInput}
                    onChangeText={setPhoneInput}
                    placeholder={t("login.phonePlaceholder")}
                    keyboardType="phone-pad"
                    autoComplete="tel"
                    textContentType="telephoneNumber"
                    maxLength={16}
                    returnKeyType="send"
                    onSubmitEditing={submitPhone}
                    editable={!busy}
                  />
                </View>
                <Text style={styles.hint}>{t("login.phoneHint")}</Text>
                <Messages error={error} notice={notice} />
                <PrimaryButton
                  testID="send-code"
                  label={t("login.sendCode")}
                  busy={busy}
                  onPress={submitPhone}
                />
              </View>
              {demoOffered ? (
                <View style={styles.card} testID="demo-card">
                  <Text style={styles.title} accessibilityRole="header">
                    {t("login.demoTitle")}
                  </Text>
                  <Text style={styles.hint}>{t("login.demoHint")}</Text>
                  <PrimaryButton
                    testID="try-demo"
                    label={t("login.tryDemo")}
                    busy={busy}
                    onPress={() => void tryDemo()}
                  />
                </View>
              ) : null}
            </>
          ) : (
            <View style={styles.card}>
              <Text style={styles.title} accessibilityRole="header">
                {t("login.codeTitle")}
              </Text>
              <Text style={styles.hint}>
                {t("login.codeSentTo", { phone: formatPhone(phone) })}
              </Text>
              <TextInput
                testID="code-input"
                accessibilityLabel={t("login.codeLabel")}
                style={[styles.input, styles.code]}
                value={code}
                onChangeText={onCodeChange}
                keyboardType="number-pad"
                autoComplete="sms-otp"
                textContentType="oneTimeCode"
                maxLength={CODE_LENGTH}
                autoFocus
                editable={!busy}
              />
              <Messages error={error} notice={notice} />
              <PrimaryButton
                testID="verify"
                label={t("login.verify")}
                busy={busy}
                onPress={() => void submitCode(code)}
              />
              <View style={styles.links}>
                <Pressable
                  testID="resend"
                  accessibilityRole="button"
                  accessibilityState={{ disabled: resendIn > 0 || busy }}
                  disabled={resendIn > 0 || busy}
                  onPress={() => void sendCode(phone, true)}
                  style={styles.link}
                >
                  <Text style={[styles.linkText, resendIn > 0 && styles.linkDisabled]}>
                    {resendIn > 0 ? t("login.resendIn", { seconds: resendIn }) : t("login.resend")}
                  </Text>
                </Pressable>
                <Pressable
                  testID="change-number"
                  accessibilityRole="button"
                  onPress={changeNumber}
                  style={styles.link}
                >
                  <Text style={styles.linkText}>{t("login.changeNumber")}</Text>
                </Pressable>
              </View>
            </View>
          )}
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

function Messages({ error, notice }: { error: string | null; notice: string | null }) {
  if (error)
    return (
      <Text
        testID="login-error"
        style={styles.error}
        accessibilityRole="alert"
        accessibilityLiveRegion="polite"
      >
        {error}
      </Text>
    );
  if (notice)
    return (
      <Text testID="login-notice" style={styles.notice} accessibilityLiveRegion="polite">
        {notice}
      </Text>
    );
  return null;
}

function PrimaryButton(props: {
  label: string;
  busy: boolean;
  onPress: () => void;
  testID: string;
}) {
  const { label, busy, onPress, testID } = props;
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityState={{ disabled: busy, busy }}
      disabled={busy}
      onPress={onPress}
      style={({ pressed }) => [styles.button, (pressed || busy) && styles.buttonPressed]}
    >
      {busy ? (
        <ActivityIndicator color={colors.onBrand} />
      ) : (
        <Text style={styles.buttonText}>{label}</Text>
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.page },
  flex: { flex: 1 },
  body: { padding: 20, gap: 16, flexGrow: 1 },
  brand: { fontSize: 22, fontWeight: "700", color: colors.brand, marginTop: 8 },
  card: { backgroundColor: colors.card, borderRadius: 12, padding: 20, gap: 12 },
  title: { fontSize: 24, fontWeight: "600", color: colors.text },
  label: { fontSize: 16, color: colors.text, fontWeight: "500" },
  hint: { fontSize: 15, color: colors.textMuted },
  phoneRow: { flexDirection: "row", alignItems: "center", gap: 8 },
  prefix: { fontSize: 20, color: colors.text },
  input: {
    minHeight: TOUCH,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    paddingHorizontal: 12,
    fontSize: 20,
    color: colors.text,
    backgroundColor: colors.card,
  },
  code: { fontSize: 28, letterSpacing: 8, textAlign: "center" },
  error: {
    color: colors.error,
    backgroundColor: colors.errorBg,
    padding: 12,
    borderRadius: 8,
    fontSize: 15,
  },
  notice: {
    color: colors.brand,
    backgroundColor: colors.brandSubtle,
    padding: 12,
    borderRadius: 8,
    fontSize: 15,
  },
  button: {
    minHeight: TOUCH,
    borderRadius: 8,
    backgroundColor: colors.brand,
    alignItems: "center",
    justifyContent: "center",
  },
  buttonPressed: { opacity: 0.8 },
  buttonText: { color: colors.onBrand, fontSize: 18, fontWeight: "600" },
  links: { flexDirection: "row", justifyContent: "space-between", flexWrap: "wrap", gap: 8 },
  link: { minHeight: 44, justifyContent: "center" },
  linkText: { color: colors.brand, fontSize: 16, fontWeight: "500" },
  linkDisabled: { color: colors.textMuted },
});
