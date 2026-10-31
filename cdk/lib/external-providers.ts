import { readFileSync } from "node:fs";

// The API key value is never read, stored, or passed through CDK. Without `secretArn` the agent
// stack creates a secret holding an empty key for the operator to fill in; with it, an existing
// secret is imported by ARN. The runtime role fetches the value itself at invocation.
export interface ExternalProviderBinding {
  readonly secretArn?: string;
  readonly kmsKeyArn?: string;
}

export function managedSecretName(namespace: string, provider: string): string {
  return `ai-diplomacy/${namespace}/${provider}`;
}

export interface ProviderRegistryEntry {
  readonly label: string;
  readonly external: boolean;
  readonly baseUrl?: string;
}

export type ProviderRegistry = Readonly<Record<string, ProviderRegistryEntry>>;

const SECRET_ARN_PATTERN =
  /^arn:aws[a-z-]*:secretsmanager:[a-z0-9-]+:\d{12}:secret:[A-Za-z0-9/_+=.@-]+$/;
const KMS_KEY_ARN_PATTERN = /^arn:aws[a-z-]*:kms:[a-z0-9-]+:\d{12}:key\/[A-Za-z0-9-]+$/;
const ALLOWED_BINDING_PROPERTIES = new Set(["secretArn", "kmsKeyArn"]);
const MAX_ECHOED_NAME_LENGTH = 64;

export const PROVIDER_REGISTRY_PATH = `${__dirname}/../../lib/config/providers.json`;

export function loadProviderRegistry(path: string = PROVIDER_REGISTRY_PATH): ProviderRegistry {
  return JSON.parse(readFileSync(path, "utf8")) as ProviderRegistry;
}

// Error messages may name the provider or property but never echo a supplied value.
const nameOf = (name: string): string => JSON.stringify(name.slice(0, MAX_ECHOED_NAME_LENGTH));

export function validateExternalProviders(
  value: unknown,
  registry: ProviderRegistry = loadProviderRegistry(),
): Readonly<Record<string, ExternalProviderBinding>> {
  if (value === undefined || value === null) {
    return {};
  }
  if (typeof value !== "object" || Array.isArray(value)) {
    throw new Error("externalProviders must be an object keyed by provider name");
  }
  const validated: Record<string, ExternalProviderBinding> = {};
  for (const [provider, binding] of Object.entries(value as Record<string, unknown>)) {
    if (!Object.hasOwn(registry, provider) || registry[provider].external !== true) {
      throw new Error(
        `externalProviders: ${nameOf(provider)} is not an external provider in providers.json`,
      );
    }
    if (typeof binding !== "object" || binding === null || Array.isArray(binding)) {
      throw new Error(`externalProviders.${nameOf(provider)} must be an object`);
    }
    const properties = binding as Record<string, unknown>;
    const unknown = Object.keys(properties).filter((key) => !ALLOWED_BINDING_PROPERTIES.has(key));
    if (unknown.length > 0) {
      throw new Error(
        `externalProviders.${nameOf(provider)} has unsupported properties ` +
          `(${unknown.map(nameOf).join(", ")}); only secretArn and kmsKeyArn are allowed`,
      );
    }
    const { secretArn, kmsKeyArn } = properties;
    if (secretArn === undefined) {
      if (kmsKeyArn !== undefined) {
        throw new Error(
          `externalProviders.${nameOf(provider)}.kmsKeyArn requires secretArn; ` +
            "created secrets use the AWS managed key",
        );
      }
      validated[provider] = {};
      continue;
    }
    if (typeof secretArn !== "string" || !SECRET_ARN_PATTERN.test(secretArn)) {
      throw new Error(
        `externalProviders.${nameOf(provider)}.secretArn must be a complete Secrets Manager secret ARN`,
      );
    }
    if (
      kmsKeyArn !== undefined &&
      (typeof kmsKeyArn !== "string" || !KMS_KEY_ARN_PATTERN.test(kmsKeyArn))
    ) {
      throw new Error(
        `externalProviders.${nameOf(provider)}.kmsKeyArn must be a KMS key ARN (arn:...:kms:...:key/<id>)`,
      );
    }
    validated[provider] = kmsKeyArn === undefined ? { secretArn } : { secretArn, kmsKeyArn };
  }
  return validated;
}

// Accepts the CDK context value as an object, a JSON object string (what `-c key='{...}'`
// yields), or a comma-separated list of provider names (`-c externalProviders=ollama-cloud`),
// each of which gets a created secret. An unparseable string is rejected without echoing it.
export function parseExternalProvidersContext(
  contextValue: unknown,
  registry?: ProviderRegistry,
): Readonly<Record<string, ExternalProviderBinding>> | undefined {
  if (contextValue === undefined || contextValue === null) {
    return undefined;
  }
  let parsed: unknown = contextValue;
  if (typeof contextValue === "string") {
    const text = contextValue.trim();
    if (text === "") {
      return undefined;
    }
    if (text.startsWith("{")) {
      try {
        parsed = JSON.parse(text);
      } catch {
        throw new Error("Context externalProviders is not valid JSON");
      }
    } else {
      parsed = Object.fromEntries(
        text
          .split(",")
          .map((name) => name.trim())
          .filter((name) => name !== "")
          .map((name) => [name, {}]),
      );
    }
  }
  return validateExternalProviders(parsed, registry);
}

export function enabledProviderNames(
  externalProviders: Readonly<Record<string, ExternalProviderBinding>> | undefined,
): string[] {
  return Object.keys(externalProviders ?? {}).sort();
}
