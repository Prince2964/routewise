/** @type {import('jest').Config} */
module.exports = {
  preset: "jest-expo",
  setupFilesAfterEnv: ["<rootDir>/jest.setup.ts"],
  testPathIgnorePatterns: ["/node_modules/", "/.expo/"],
  // pnpm keeps packages under node_modules/.pnpm/<name>@<version>/node_modules/<name>, so the
  // React Native / Expo packages that ship untranspiled code must match there too.
  transformIgnorePatterns: [
    "node_modules/(?!(?:\\.pnpm/[^/]+/node_modules/)?(?:(?:jest-)?react-native|@react-native(?:-community)?|expo(?:nent)?|@expo(?:nent)?/.*|expo-.*|react-navigation|@react-navigation/.*|i18next|react-i18next))",
  ],
};
