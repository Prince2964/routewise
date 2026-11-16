/// <reference types="expo/types" />

// Expo inlines EXPO_PUBLIC_* variables at build time. Declare the ones the app reads.
declare namespace NodeJS {
  interface ProcessEnv {
    EXPO_PUBLIC_API_URL?: string;
  }
}
