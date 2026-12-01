module.exports = {
  clearMocks: true,
  // Only measured with `npm run coverage` (jest --coverage); plain `npm test` stays fast.
  collectCoverageFrom: ["bin/**/*.ts", "lib/**/*.ts", "!**/*.d.ts"],
  coverageDirectory: "coverage",
  coverageReporters: ["text", "html", "lcov", "json-summary"],
  moduleFileExtensions: ["js", "json", "ts"],
  roots: ["<rootDir>/test"],
  // Jest never fires the exit handler CDK uses to delete the temporary cloud assemblies that
  // `new App()` creates, so without this every run leaks ~70MB per App into /tmp.
  setupFilesAfterEnv: ["aws-cdk-lib/testhelpers/jest-autoclean"],
  testEnvironment: "node",
  transform: {
    "^.+\\.tsx?$": ["ts-jest", { tsconfig: "tsconfig.json" }],
  },
};
