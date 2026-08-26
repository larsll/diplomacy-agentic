module.exports = {
  clearMocks: true,
  moduleFileExtensions: ["js", "json", "ts"],
  roots: ["<rootDir>/test"],
  testEnvironment: "node",
  transform: {
    "^.+\\.tsx?$": ["ts-jest", { tsconfig: "tsconfig.json" }],
  },
};
