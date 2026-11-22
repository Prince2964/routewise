/**
 * Hindi and English from the first screen (#15). Language choice: what the driver picked
 * (stored on the phone), else the phone's language if it's Hindi, else English.
 *
 * Server errors arrive as codes (`invalid_code`, `too_many_requests`, ...) and are translated
 * under `errors.*`, so the API's English messages never reach the screen.
 */
import i18n from "i18next";
import { getLocales } from "expo-localization";
import * as SecureStore from "expo-secure-store";
import { initReactI18next } from "react-i18next";

import en from "./en.json";
import hi from "./hi.json";

export const LANGUAGES = ["en", "hi"] as const;
export type Language = (typeof LANGUAGES)[number];

const STORE_KEY = "rw.language";

export function isLanguage(value: unknown): value is Language {
  return LANGUAGES.includes(value as Language);
}

export function deviceLanguage(): Language {
  const code = getLocales()[0]?.languageCode;
  return code === "hi" ? "hi" : "en";
}

export async function storedLanguage(): Promise<Language | null> {
  try {
    const value = await SecureStore.getItemAsync(STORE_KEY);
    return isLanguage(value) ? value : null;
  } catch {
    return null;
  }
}

export async function setLanguage(lng: Language): Promise<void> {
  await i18n.changeLanguage(lng);
  try {
    await SecureStore.setItemAsync(STORE_KEY, lng);
  } catch {
    // Not remembering the choice is fine; it still applies now.
  }
}

/** Synchronous start in the phone's language, so the first frame is already translated. */
i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, hi: { translation: hi } },
  lng: deviceLanguage(),
  fallbackLng: "en",
  interpolation: { escapeValue: false }, // React escapes already
  returnNull: false,
});

/** Then switch to the stored choice, if the driver made one. */
export async function restoreLanguage(): Promise<void> {
  const lng = await storedLanguage();
  if (lng && lng !== i18n.language) await i18n.changeLanguage(lng);
}

export default i18n;
