export const PERSONALITY_FIELDS = {
  AGENT_PERSONALITY_STYLE: ["off", "friendly", "professional"],
  AGENT_PERSONALITY_LANGUAGE: ["auto", "pl", "en", "de"],
  AGENT_PERSONALITY_REPLY_LENGTH: ["default", "short", "standard", "detailed"],
  AGENT_PERSONALITY_REPLY_FORMAT: ["default", "prose", "bullets", "checklist"],
  AGENT_PERSONALITY_LEARN_FROM_CHAT: ["false", "true"],
  AGENT_PERSONALITY_PRESENCE: ["off", "face", "face_and_voice"],
} as const;

export type PersonalityKey = keyof typeof PERSONALITY_FIELDS;
export type PersonalityConfig = Record<PersonalityKey, string>;
export const PERSONALITY_KEYS = Object.keys(PERSONALITY_FIELDS) as PersonalityKey[];

export const DEFAULT_PERSONALITY: PersonalityConfig = {
  AGENT_PERSONALITY_STYLE: "off",
  AGENT_PERSONALITY_LANGUAGE: "auto",
  AGENT_PERSONALITY_REPLY_LENGTH: "default",
  AGENT_PERSONALITY_REPLY_FORMAT: "default",
  AGENT_PERSONALITY_LEARN_FROM_CHAT: "false",
  AGENT_PERSONALITY_PRESENCE: "off",
};

export function isPersonalityKey(key: string | null): key is PersonalityKey {
  return key !== null && Object.hasOwn(PERSONALITY_FIELDS, key);
}

export function readPersonality(config: Record<string, unknown> | null | undefined): PersonalityConfig {
  const values = { ...DEFAULT_PERSONALITY };
  for (const key of PERSONALITY_KEYS) {
    const value = config?.[key];
    const options: readonly string[] = PERSONALITY_FIELDS[key];
    if (typeof value !== "string" || !options.includes(value)) {
      throw new Error("invalid_personality_config");
    }
    values[key] = value;
  }
  return values;
}
