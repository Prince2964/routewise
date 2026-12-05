/** @type {import('jest').Config} */
module.exports = {
  preset: "jest-expo",
  setupFilesAfterEnv: ["<rootDir>/jest.setup.ts"],
  // On a cold cache (CI, or a first local run) a file's first test also pays for transforming
  // and loading React Native, which can take over Jest's default 5 s. A test that times out
  // leaves its act() running into the next ones ("overlapping act() calls"), so one slow start
  // failed several tests at random. Fake timers keep the tests themselves fast.
  testTimeout: 30_000,
  testPathIgnorePatterns: ["/node_modules/", "/.expo/"],
  // pnpm keeps packages under node_modules/.pnpm/<name>@<version>/node_modules/<name>, so the
  // React Native / Expo packages that ship untranspiled code must match there too.
  transformIgnorePatterns: [
    "node_modules/(?!(?:\\.pnpm/[^/]+/node_modules/)?(?:(?:jest-)?react-native|@react-native(?:-community)?|expo(?:nent)?|@expo(?:nent)?/.*|expo-.*|react-navigation|@react-navigation/.*|i18next|react-i18next))",
  ],
};
