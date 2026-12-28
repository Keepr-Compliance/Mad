/**
 * BACKLOG-3363 C8: on Windows on ARM a finished iPhone setup (Apple Devices) is a
 * working texts source, so it satisfies the onboarding data-source floor there as
 * on any other PC. A skipped one does not.
 */
import type { OnboardingContext } from "../../types";
import { getSatisfyingSource, hasMinimumDataSource } from "../dataSourceFloor";

function makeContext(overrides: Partial<OnboardingContext> = {}): OnboardingContext {
  return {
    platform: "windows",
    phoneType: "iphone",
    emailConnected: false,
    connectedEmail: null,
    emailSkipped: true,
    driverSkipped: false,
    driverSetupComplete: true,
    permissionsGranted: undefined,
    termsAccepted: true,
    emailProvider: null,
    authProvider: "google",
    isNewUser: true,
    isDatabaseInitialized: true,
    userId: null,
    isUserVerifiedInLocalDb: false,
    isResumedFromFdaRelaunch: false,
    ...overrides,
  };
}

function setArmFlag(value: boolean | undefined) {
  const system = (window.api as unknown as { system: Record<string, unknown> }).system;
  if (value === undefined) delete system.isWindowsArm64;
  else system.isWindowsArm64 = value;
}

afterEach(() => setArmFlag(undefined));

describe("data-source floor on Windows on ARM (BACKLOG-3363 C8)", () => {
  it("ARM: iPhone + driverSetupComplete satisfies the floor", () => {
    setArmFlag(true);
    expect(getSatisfyingSource(makeContext())).toBe("texts-iphone-driver");
    expect(hasMinimumDataSource(makeContext())).toBe(true);
  });

  it("ARM: a skipped driver step does not", () => {
    setArmFlag(true);
    const skipped = makeContext({ driverSetupComplete: false, driverSkipped: true });
    expect(getSatisfyingSource(skipped)).toBeNull();
    expect(hasMinimumDataSource(skipped)).toBe(false);
  });

  it("ARM: email still satisfies the floor", () => {
    setArmFlag(true);
    expect(getSatisfyingSource(makeContext({ emailConnected: true }))).toBe("email");
  });

  it("normal Windows PC: iPhone + driverSetupComplete satisfies via texts-iphone-driver", () => {
    expect(getSatisfyingSource(makeContext())).toBe("texts-iphone-driver");
    setArmFlag(false);
    expect(getSatisfyingSource(makeContext())).toBe("texts-iphone-driver");
  });
});
