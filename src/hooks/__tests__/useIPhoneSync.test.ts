/**
 * Unit tests for useIPhoneSync hook
 * Tests iPhone device detection, sync functionality, and error handling
 */

import { renderHook, act } from "@testing-library/react";
import { useIPhoneSync, syncStateRef, UNSEAL_MESSAGE_PREFIX } from "../useIPhoneSync";
import { syncOrchestrator } from "../../services/SyncOrchestratorService";
import { deriveIPhonePill } from "../../appCore/shell/syncPillState";

// BACKLOG-1919: useIPhoneSync now sources platform via usePlatform() (renderer-
// safe, IPC-backed) instead of `process.platform` (undefined in the sandboxed
// renderer). Mock the context hook so tests can drive isWindows/isMacOS
// directly — mirrors the SupportWidget.test.tsx pattern.
let mockPlatform: { isWindows: boolean; isMacOS: boolean; isLinux: boolean; platform: string } = {
  isWindows: false,
  isMacOS: false,
  isLinux: true,
  platform: "linux",
};
jest.mock("../../contexts/PlatformContext", () => ({
  usePlatform: () => mockPlatform,
}));

const setMockPlatform = (platform: "windows" | "macos" | "linux") => {
  mockPlatform = {
    isWindows: platform === "windows",
    isMacOS: platform === "macos",
    isLinux: platform === "linux",
    platform,
  };
};

describe("useIPhoneSync", () => {
  let consoleErrorSpy: jest.SpyInstance;
  let consoleWarnSpy: jest.SpyInstance;
  let consoleLogSpy: jest.SpyInstance;

  // Store callbacks for triggering events in tests
  let deviceConnectedCallback: ((device: unknown) => void) | null = null;
  let deviceDisconnectedCallback: (() => void) | null = null;
  let syncProgressCallback: ((progress: unknown) => void) | null = null;
  let syncErrorCallback: ((err: { message: string }) => void) | null = null;
  let syncCompleteCallback: ((data: unknown) => void) | null = null;
  let waitingForPasscodeCallback: (() => void) | null = null;
  let passcodeEnteredCallback: (() => void) | null = null;
  let storageCompleteCallback: ((result: unknown) => void) | null = null;
  let storageErrorCallback: ((err: { error: string }) => void) | null = null;

  const mockDevice = {
    udid: "test-udid-123",
    name: "Test iPhone",
    productType: "iPhone14,2",
    productVersion: "17.0",
    serialNumber: "ABC123",
    isConnected: true,
  };

  const setupSyncApiMock = () => {
    return {
      startDetection: jest.fn(),
      stopDetection: jest.fn(),
      start: jest.fn().mockResolvedValue({ success: true }),
      cancel: jest.fn().mockResolvedValue(undefined),
      getUnifiedStatus: jest.fn().mockResolvedValue({
        isAnyOperationRunning: false,
        currentOperation: null,
      }),
      onDeviceConnected: jest.fn((cb) => {
        deviceConnectedCallback = cb;
        return jest.fn();
      }),
      onDeviceDisconnected: jest.fn((cb) => {
        deviceDisconnectedCallback = cb;
        return jest.fn();
      }),
      onProgress: jest.fn((cb) => {
        syncProgressCallback = cb;
        return jest.fn();
      }),
      onError: jest.fn((cb) => {
        syncErrorCallback = cb;
        return jest.fn();
      }),
      onComplete: jest.fn((cb) => {
        syncCompleteCallback = cb;
        return jest.fn();
      }),
      onWaitingForPasscode: jest.fn((cb) => {
        waitingForPasscodeCallback = cb;
        return jest.fn();
      }),
      onPasscodeEntered: jest.fn((cb) => {
        passcodeEnteredCallback = cb;
        return jest.fn();
      }),
      onStorageComplete: jest.fn((cb) => {
        storageCompleteCallback = cb;
        return jest.fn();
      }),
      onStorageError: jest.fn((cb) => {
        storageErrorCallback = cb;
        return jest.fn();
      }),
    };
  };

  beforeEach(() => {
    jest.useFakeTimers();

    // BACKLOG-1919: Reset the mocked platform between tests (default: not
    // Windows/macOS) so platform-gated behavior doesn't leak across tests.
    setMockPlatform("linux");

    // Reset sync state ref
    syncStateRef.isActive = false;
    syncStateRef.deferredLogout = false;

    // Reset callbacks
    deviceConnectedCallback = null;
    deviceDisconnectedCallback = null;
    syncProgressCallback = null;
    syncErrorCallback = null;
    syncCompleteCallback = null;
    waitingForPasscodeCallback = null;
    passcodeEnteredCallback = null;
    storageCompleteCallback = null;
    storageErrorCallback = null;

    // Setup console spies
    consoleErrorSpy = jest.spyOn(console, "error").mockImplementation();
    consoleWarnSpy = jest.spyOn(console, "warn").mockImplementation();
    consoleLogSpy = jest.spyOn(console, "log").mockImplementation();

    // Setup basic window.api mock with device API (fallback path)
    (window as any).api = {
      device: {
        startDetection: jest.fn(),
        stopDetection: jest.fn(),
        onConnected: jest.fn(() => jest.fn()),
        onDisconnected: jest.fn(() => jest.fn()),
      },
      backup: {
        start: jest.fn(),
        startWithPassword: jest.fn(),
        cancel: jest.fn(),
        onProgress: jest.fn(() => jest.fn()),
        onError: jest.fn(() => jest.fn()),
        checkStatus: jest.fn().mockResolvedValue({ success: true, lastSyncTime: null }),
      },
    };
  });

  afterEach(() => {
    jest.useRealTimers();
    consoleErrorSpy.mockRestore();
    consoleWarnSpy.mockRestore();
    consoleLogSpy.mockRestore();
    syncStateRef.isActive = false;
  });

  describe("initialization", () => {
    it("should start with default state", () => {
      const { result } = renderHook(() => useIPhoneSync());

      expect(result.current.isConnected).toBe(false);
      expect(result.current.device).toBeNull();
      expect(result.current.syncStatus).toBe("idle");
      expect(result.current.progress).toBeNull();
      expect(result.current.error).toBeNull();
      expect(result.current.appleEncryptedBackup).toBe(false);
    });

    it("should provide all required hook methods", () => {
      const { result } = renderHook(() => useIPhoneSync());

      expect(typeof result.current.startSync).toBe("function");
      // BACKLOG-3881: no password entry point remains.
      expect((result.current as unknown as Record<string, unknown>).submitPassword).toBeUndefined();
      expect(typeof result.current.cancelSync).toBe("function");
    });

    it("should start device detection on mount", () => {
      renderHook(() => useIPhoneSync());

      // `device!`: WindowApi types the namespace as optional, but the mock installed
      // by this suite always defines it (the missing-API case is tested separately).
      expect(window.api.device!.startDetection as jest.Mock).toHaveBeenCalled();
    });

    it("should stop detection on unmount", () => {
      const { unmount } = renderHook(() => useIPhoneSync());

      unmount();

      expect(window.api.device!.stopDetection as jest.Mock).toHaveBeenCalled();
    });
  });

  describe("API unavailable scenarios", () => {
    it("should handle missing device API gracefully", () => {
      (window as any).api = {};

      const { result } = renderHook(() => useIPhoneSync());

      expect(result.current.isConnected).toBe(false);
      expect(result.current.device).toBeNull();
    });

    it("should handle missing backup API gracefully", () => {
      (window as any).api = {
        device: {
          startDetection: jest.fn(),
          stopDetection: jest.fn(),
          onConnected: jest.fn(() => jest.fn()),
          onDisconnected: jest.fn(() => jest.fn()),
        },
      };

      const { result } = renderHook(() => useIPhoneSync());

      expect(result.current).toBeDefined();
      expect(typeof result.current.startSync).toBe("function");
    });

    it("should handle completely missing window.api", () => {
      delete (window as any).api;

      const { result } = renderHook(() => useIPhoneSync());

      expect(result.current.isConnected).toBe(false);
      expect(result.current.device).toBeNull();
    });
  });

  describe("error logging", () => {
    it("should log error when starting sync without device", async () => {
      const { result } = renderHook(() => useIPhoneSync());

      await result.current.startSync();

      expect(consoleErrorSpy).toHaveBeenCalledWith(
        expect.stringContaining("[ERROR] [useIPhoneSync] Cannot start sync: No device connected"),
      );
    });

  });

  describe("sync API path", () => {
    it("should use sync API when available", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      renderHook(() => useIPhoneSync());

      expect(syncApi.startDetection).toHaveBeenCalled();
      expect(syncApi.onDeviceConnected).toHaveBeenCalled();
      expect(syncApi.onDeviceDisconnected).toHaveBeenCalled();
      expect(syncApi.onProgress).toHaveBeenCalled();
    });

    it("should stop sync detection on unmount", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { unmount } = renderHook(() => useIPhoneSync());
      unmount();

      expect(syncApi.stopDetection).toHaveBeenCalled();
    });

    it("should provide checkSyncStatus function", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      expect(typeof result.current.checkSyncStatus).toBe("function");
    });

    it("should provide isWaitingForPasscode state", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      expect(result.current.isWaitingForPasscode).toBe(false);
    });

    it("should provide syncLocked state", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      expect(result.current.syncLocked).toBe(false);
      expect(result.current.lockReason).toBeNull();
    });
  });

  describe("device connection events", () => {
    it("should update state when device connects via sync API", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        // Allow promises to resolve
        await Promise.resolve();
      });

      expect(result.current.isConnected).toBe(true);
      expect(result.current.device).toEqual({
        udid: mockDevice.udid,
        name: mockDevice.name,
        productType: mockDevice.productType,
        productVersion: mockDevice.productVersion,
        serialNumber: mockDevice.serialNumber,
        isConnected: true,
      });
      expect(result.current.error).toBeNull();
    });

    it("should clear device state on disconnect", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      // Connect first
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      expect(result.current.isConnected).toBe(true);

      // Then disconnect
      act(() => {
        deviceDisconnectedCallback?.();
      });

      expect(result.current.isConnected).toBe(false);
      expect(result.current.device).toBeNull();
    });

    it("should fetch last sync time on device connect", async () => {
      const syncApi = setupSyncApiMock();
      const getIPhoneLastSyncTimeMock = jest.fn().mockResolvedValue({
        lastSyncTime: "2024-01-15T10:00:00Z",
      });
      (syncApi as any).getIPhoneLastSyncTime = getIPhoneLastSyncTimeMock;
      (window as any).api = { sync: syncApi };

      renderHook(() => useIPhoneSync());

      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(getIPhoneLastSyncTimeMock).toHaveBeenCalledWith(mockDevice.udid);
    });
  });

  describe("sync progress handling", () => {
    it("should update progress during backup phase", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      // Connect device and start sync
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      // syncStateRef.isActive must be true for progress events to be processed
      syncStateRef.isActive = true;

      act(() => {
        syncProgressCallback?.({
          phase: "backup",
          overallProgress: 25,
          message: "Backing up...",
        });
      });

      expect(result.current.progress).toEqual({
        phase: "backing_up",
        percent: 25,
        message: "Backing up...",
        bytesProcessed: undefined,
        processedFiles: undefined,
        estimatedTotalBytes: undefined,
      });
    });

    // BACKLOG-2907: the prior-backup signal is produced in the main process and
    // consumed by SyncProgress.tsx to decide whether to claim a first sync. This
    // hook is the only link in that chain, and dropping the mapping here would be
    // INVISIBLE today — "exists" and "unknown" render identically while `"none"`
    // is unproducible (see BACKLOG-2917). It would only surface after 2917 lands,
    // as a banner that never appears, which is indistinguishable from the
    // documented pre-2917 behaviour. Hence an explicit control now.
    it("carries priorBackup through from the IPC payload into progress state", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());
      syncStateRef.isActive = true;

      act(() => {
        syncProgressCallback?.({
          phase: "backup",
          overallProgress: 25,
          message: "Backing up...",
          priorBackup: "exists",
        });
      });

      expect(result.current.progress?.priorBackup).toBe("exists");
    });

    it("leaves priorBackup undefined when the payload carries no signal", () => {
      // A main process predating the field. The component reads undefined as
      // "unknown" and renders nothing — it must never be defaulted to a real
      // answer here, where the default would be invisible to the component.
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());
      syncStateRef.isActive = true;

      act(() => {
        syncProgressCallback?.({
          phase: "backup",
          overallProgress: 25,
          message: "Backing up...",
        });
      });

      expect(result.current.progress?.priorBackup).toBeUndefined();
    });

    // BACKLOG-3816 S4-C: the unseal ("Preparing your saved iPhone backup...") arrives as a
    // phase:"cleanup" tick before the transfer. During a sync it must show in the sync
    // screen without moving the bar; after the transfer the banner owns it (no double line).
    describe("cleanup ticks (kept-backup unseal / seal)", () => {
      const PREPARING = "Preparing your saved iPhone backup (3 of 10 files)...";

      it("before the transfer: the message shows in the sync UI and the bar does not move", () => {
        const syncApi = setupSyncApiMock();
        (window as any).api = { sync: syncApi };
        const { result } = renderHook(() => useIPhoneSync());
        syncStateRef.isActive = true;

        act(() => {
          syncProgressCallback?.({ phase: "backup", overallProgress: 25, message: "Backing up..." });
        });
        act(() => {
          syncProgressCallback?.({ phase: "cleanup", overallProgress: 30, message: PREPARING });
        });

        expect(result.current.progress).toMatchObject({ phase: "backing_up", percent: 25, message: PREPARING });
      });

      it("the first tick of a sync (no progress yet) still shows the message", () => {
        const syncApi = setupSyncApiMock();
        (window as any).api = { sync: syncApi };
        const { result } = renderHook(() => useIPhoneSync());
        syncStateRef.isActive = true;

        act(() => {
          syncProgressCallback?.({ phase: "cleanup", overallProgress: 30, message: PREPARING });
        });

        expect(result.current.progress).toMatchObject({ phase: "backing_up", percent: 0, message: PREPARING });
      });

      it("a BACKGROUND seal tick during the transfer is dropped (founder QA: it read as the sync under 'Exporting - Keep connected')", () => {
        const syncApi = setupSyncApiMock();
        (window as any).api = { sync: syncApi };
        const { result } = renderHook(() => useIPhoneSync());
        syncStateRef.isActive = true;

        act(() => {
          syncProgressCallback?.({ phase: "backup", overallProgress: 25, message: "Backing up..." });
        });
        act(() => {
          syncProgressCallback?.({ phase: "cleanup", overallProgress: 12, message: "Securing your iPhone backup… 12%" });
        });

        expect(result.current.progress).toMatchObject({ phase: "backing_up", percent: 25, message: "Backing up..." });
      });

      it("the unseal prefix matches what the main process writes", () => {
        // eslint-disable-next-line @typescript-eslint/no-require-imports
        const { describeBackupAtRestProgress } = require("../../../electron/services/atRest/backupAtRest");
        const line = describeBackupAtRestProgress({ udid: "u", phase: "unsealing", done: 1, total: 2 }).message;
        expect(line.startsWith(UNSEAL_MESSAGE_PREFIX)).toBe(true);
        const sealing = describeBackupAtRestProgress({ udid: "u", phase: "sealing", done: 1, total: 2 }).message;
        expect(sealing.startsWith(UNSEAL_MESSAGE_PREFIX)).toBe(false);
      });

      it("after the transfer (extracting): dropped, so the banner is the only place it shows", () => {
        const syncApi = setupSyncApiMock();
        (window as any).api = { sync: syncApi };
        const { result } = renderHook(() => useIPhoneSync());
        syncStateRef.isActive = true;

        act(() => {
          syncProgressCallback?.({ phase: "parsing-messages", overallProgress: 60, message: "Reading messages" });
        });
        act(() => {
          syncProgressCallback?.({ phase: "cleanup", overallProgress: 40, message: "Securing your iPhone backup… 40%" });
        });

        expect(result.current.progress).toMatchObject({ phase: "extracting", percent: 60, message: "Reading messages" });
      });
    });

    it("should map decrypting phase to extracting", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());
      syncStateRef.isActive = true;

      act(() => {
        syncProgressCallback?.({
          phase: "decrypting",
          overallProgress: 50,
          message: "Decrypting backup...",
        });
      });

      expect(result.current.progress?.phase).toBe("extracting");
    });

    it("should map parsing phases to extracting", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());
      syncStateRef.isActive = true;

      act(() => {
        syncProgressCallback?.({
          phase: "parsing-messages",
          overallProgress: 60,
          message: "Parsing messages...",
        });
      });

      expect(result.current.progress?.phase).toBe("extracting");

      act(() => {
        syncProgressCallback?.({
          phase: "parsing-contacts",
          overallProgress: 70,
        });
      });

      expect(result.current.progress?.phase).toBe("extracting");

      act(() => {
        syncProgressCallback?.({
          phase: "resolving",
          overallProgress: 80,
        });
      });

      expect(result.current.progress?.phase).toBe("extracting");
    });

    it("should map complete phase", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());
      syncStateRef.isActive = true;

      act(() => {
        syncProgressCallback?.({
          phase: "complete",
          overallProgress: 100,
          message: "Complete",
        });
      });

      expect(result.current.progress?.phase).toBe("complete");
      expect(result.current.progress?.percent).toBe(100);
    });

    it("should include backup progress details", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());
      syncStateRef.isActive = true;

      act(() => {
        syncProgressCallback?.({
          phase: "backup",
          overallProgress: 30,
          message: "Transferring...",
          estimatedTotalBytes: 1000000,
          backupProgress: {
            bytesTransferred: 300000,
            filesTransferred: 50,
          },
        });
      });

      expect(result.current.progress).toEqual({
        phase: "backing_up",
        percent: 30,
        message: "Transferring...",
        bytesProcessed: 300000,
        processedFiles: 50,
        estimatedTotalBytes: 1000000,
        // BACKLOG-3416: ~293 KiB would promote to KB; the unit is floored at MB.
        displayUnitIndex: 2,
      });
    });
  });

  // BACKLOG-3881: Keepr does not read Apple-encrypted backups. The result flag shows the
  // turn-it-off steps; no password is sent and nothing retries on its own.
  describe("Apple-encrypted backup", () => {
    const MESSAGE = "Your iPhone backups are password-protected by Apple.";

    async function connectedHook(start: jest.Mock) {
      const syncApi = setupSyncApiMock();
      syncApi.start = start;
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };
      const hook = renderHook(() => useIPhoneSync());
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });
      return { hook, syncApi };
    }

    it("a flagged result sets appleEncryptedBackup and the error, sends no password, and does not retry", async () => {
      const start = jest.fn().mockResolvedValue({ success: false, error: MESSAGE, appleEncryptedBackup: true });
      const { hook } = await connectedHook(start);

      await act(async () => {
        await hook.result.current.startSync();
      });
      // Let any follow-up work the hook might schedule run before counting calls.
      await act(async () => {
        jest.advanceTimersByTime(60_000);
        await Promise.resolve();
      });

      expect(hook.result.current.appleEncryptedBackup).toBe(true);
      expect(hook.result.current.syncStatus).toBe("error");
      expect(hook.result.current.error).toBe(MESSAGE);
      expect(start).toHaveBeenCalledTimes(1);
      expect(start.mock.calls[0][0]).toEqual({ udid: mockDevice.udid, forceFullBackup: false });
    });

    it("the next Sync clears the flag before it runs", async () => {
      const start = jest
        .fn()
        .mockResolvedValueOnce({ success: false, error: MESSAGE, appleEncryptedBackup: true })
        .mockResolvedValueOnce({ success: true });
      const { hook } = await connectedHook(start);

      await act(async () => {
        await hook.result.current.startSync();
      });
      expect(hook.result.current.appleEncryptedBackup).toBe(true);
      await act(async () => {
        await hook.result.current.startSync();
      });
      expect(hook.result.current.appleEncryptedBackup).toBe(false);
    });

    it("an ordinary failure is not reported as an encrypted backup", async () => {
      const start = jest.fn().mockResolvedValue({ success: false, error: "lost" });
      const { hook } = await connectedHook(start);
      await act(async () => {
        await hook.result.current.startSync();
      });
      expect(hook.result.current.syncStatus).toBe("error");
      expect(hook.result.current.appleEncryptedBackup).toBe(false);
    });
  });

  describe("passcode waiting events", () => {
    it("should set isWaitingForPasscode when waiting event fires", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());
      syncStateRef.isActive = true;

      act(() => {
        waitingForPasscodeCallback?.();
      });

      expect(result.current.isWaitingForPasscode).toBe(true);
      expect(result.current.progress?.message).toContain("preparing the export");
    });

    it("should clear isWaitingForPasscode when passcode entered", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());
      syncStateRef.isActive = true;

      act(() => {
        waitingForPasscodeCallback?.();
      });

      expect(result.current.isWaitingForPasscode).toBe(true);

      act(() => {
        passcodeEnteredCallback?.();
      });

      expect(result.current.isWaitingForPasscode).toBe(false);
    });
  });

  // BACKLOG-4115 (founder, 2.45.0-pre.3): the "device has not started sending"
  // flag from a FAILED run carried into the next run, so the new run opened on
  // "Waiting for iPhone" and the title-bar pill went off the arc. Event shapes
  // transcribed from electron/handlers/syncHandlers.ts:584 ("sync:waiting-for-passcode", {})
  // and :609 ("sync:error", { message, userError }); userError = formatBackupSizeUnknownError
  // (electron/services/diagnostics/userFacingErrors.ts:95-102).
  describe("a new run starts clean after a failed one (BACKLOG-4115)", () => {
    const failedRun = async () => {
      const syncApi = setupSyncApiMock();
      syncApi.start = jest.fn(() => new Promise(() => {})); // the new run stays running
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };
      const hook = renderHook(() => useIPhoneSync());
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });
      syncStateRef.isActive = true;
      act(() => {
        waitingForPasscodeCallback?.();
      });
      act(() => {
        (syncErrorCallback as unknown as (e: unknown) => void)?.({
          message: "Couldn't check there's room for this backup",
          userError: { title: "Couldn't check there's room for this backup", description: "", actionSuggestion: "", code: "BACKUP_SIZE_UNKNOWN" },
        });
      });
      return hook;
    };

    it("the failed run leaves syncStatus error with the waiting flag still set (the precondition)", async () => {
      const hook = await failedRun();
      expect(hook.result.current.syncStatus).toBe("error");
      expect(hook.result.current.isWaitingForPasscode).toBe(true);
      expect(deriveIPhonePill(hook.result.current, true, Date.now()).tone).toBe("danger");
    });

    it("startSync: syncing, waiting flag cleared, fresh progress, and the pill is the arc", async () => {
      const hook = await failedRun();
      act(() => {
        jest.advanceTimersByTime(60_000); // the founder's 60 s gap (and any retry hold)
      });
      await act(async () => {
        void hook.result.current.startSync();
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(hook.result.current.syncStatus).toBe("syncing");
      expect(hook.result.current.isWaitingForPasscode).toBe(false);
      expect(hook.result.current.progress?.phase).toBe("preparing");
      expect(hook.result.current.userError).toBeNull();
      const pill = deriveIPhonePill(hook.result.current, true, Date.now());
      expect(pill.tone).toBe("arc");
      expect(pill.tooltip).toBe("Backing up · 0%");
    });

    it.each(["dismissSync", "cancelSync"] as const)("%s also clears the waiting flag", async (fn) => {
      const hook = await failedRun();
      await act(async () => {
        await (fn === "cancelSync" ? hook.result.current.cancelSync("progress-cancel") : hook.result.current.dismissSync());
      });
      expect(hook.result.current.isWaitingForPasscode).toBe(false);
    });
  });

  describe("sync error handling", () => {
    it("should set error state on sync error event", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      act(() => {
        syncErrorCallback?.({ message: "Backup failed: device locked" });
      });

      expect(result.current.syncStatus).toBe("error");
      expect(result.current.error).toBe("Backup failed: device locked");
    });

    it("should handle sync complete with failure", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      // BACKLOG-2328: model an active sync so the guarded onComplete handler runs.
      syncStateRef.isActive = true;
      act(() => {
        syncCompleteCallback?.({ success: false, error: "Extraction failed" });
      });

      expect(result.current.syncStatus).toBe("error");
      expect(result.current.error).toBe("Extraction failed");
    });
  });

  describe("sync complete handling", () => {
    it("should update state on successful sync extraction", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      // BACKLOG-2328: model an active sync so the guarded onComplete handler runs.
      syncStateRef.isActive = true;
      act(() => {
        syncCompleteCallback?.({
          success: true,
          messageCount: 500,
          contactCount: 50,
          conversationCount: 25,
        });
      });

      expect(result.current.syncStatus).toBe("syncing"); // Still syncing while storing
      expect(result.current.progress?.phase).toBe("storing");
      expect(result.current.progress?.message).toContain("500");
    });
  });

  describe("storage complete handling", () => {
    it("should update state on storage complete", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      // BACKLOG-2328: model an active sync so the guarded onStorageComplete handler runs.
      syncStateRef.isActive = true;
      act(() => {
        storageCompleteCallback?.({
          messagesStored: 500,
          contactsStored: 50,
          duration: 5000,
        });
      });

      expect(result.current.syncStatus).toBe("complete");
      expect(result.current.progress?.phase).toBe("complete");
      expect(result.current.progress?.percent).toBe(100);
      expect(result.current.lastSyncTime).toBeInstanceOf(Date);
    });

    it("should handle storage error gracefully", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      // BACKLOG-2328: model an active sync so the guarded onStorageError handler runs.
      syncStateRef.isActive = true;
      act(() => {
        storageErrorCallback?.({ error: "Database write failed" });
      });

      // Still marks as complete since extraction succeeded
      expect(result.current.syncStatus).toBe("complete");
      expect(result.current.progress?.phase).toBe("complete");
    });
  });

  describe("startSync", () => {
    it("should set error when no device connected", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      await act(async () => {
        await result.current.startSync();
      });

      expect(result.current.error).toBe("No device connected");
    });

    it("should set error when sync API not available", async () => {
      (window as any).api = { device: { startDetection: jest.fn(), stopDetection: jest.fn(), onConnected: jest.fn(() => jest.fn()), onDisconnected: jest.fn(() => jest.fn()) } };

      const { result } = renderHook(() => useIPhoneSync());

      // Manually set device to simulate connected state
      await act(async () => {
        // We can't directly connect a device without the sync API path,
        // so this tests the fallback error handling
        await result.current.startSync();
      });

      expect(result.current.error).toBe("No device connected");
    });

    it("should start sync with connected device", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      // Connect device first
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      await act(async () => {
        await result.current.startSync();
      });

      expect(syncApi.start).toHaveBeenCalledWith({
        udid: mockDevice.udid,
        forceFullBackup: false,
      });
      expect(result.current.syncStatus).toBe("syncing");
    });

    it("should block sync when another operation is running", async () => {
      const syncApi = setupSyncApiMock();
      syncApi.getUnifiedStatus.mockResolvedValue({
        isAnyOperationRunning: true,
        currentOperation: "email_sync",
      });
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      // Connect device
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      await act(async () => {
        await result.current.startSync();
      });

      expect(result.current.syncLocked).toBe(true);
      expect(result.current.lockReason).toBe("email_sync");
      expect(syncApi.start).not.toHaveBeenCalled();
    });

    it("should handle sync start failure", async () => {
      const syncApi = setupSyncApiMock();
      syncApi.start.mockResolvedValue({ success: false, error: "Device not trusted" });
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      await act(async () => {
        await result.current.startSync();
      });

      expect(result.current.syncStatus).toBe("error");
      expect(result.current.error).toBe("Device not trusted");
    });

    it("should handle sync start exception", async () => {
      const syncApi = setupSyncApiMock();
      syncApi.start.mockRejectedValue(new Error("Connection timeout"));
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      await act(async () => {
        await result.current.startSync();
      });

      expect(result.current.syncStatus).toBe("error");
      expect(result.current.error).toBe("Connection timeout");
    });

    it("should block sync when deferredLogout is pending (TASK-2109)", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      // Connect device
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      // Set deferred logout flag
      syncStateRef.deferredLogout = true;

      await act(async () => {
        await result.current.startSync();
      });

      expect(syncApi.start).not.toHaveBeenCalled();
      expect(result.current.error).toBe("Session expired. Please sign in again.");
    });
  });

  describe("cancelSync", () => {
    it("should cancel ongoing sync", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      await act(async () => {
        await result.current.cancelSync("progress-cancel");
      });

      // BACKLOG-3816: the trigger reaches the IPC, so main can attribute the cancel.
      expect(syncApi.cancel).toHaveBeenCalledWith("progress-cancel");
      // BACKLOG-2333: cancel resets to the clean "idle" state (no distinct
      // "cancelled" terminal state) so the modal renders the normal start screen.
      expect(result.current.syncStatus).toBe("idle");
      expect(result.current.progress).toBeNull();
      expect(result.current.appleEncryptedBackup).toBe(false);
      expect(result.current.error).toBeNull();
    });

    // BACKLOG-3463: the anchor for the Try Again route. The failed-sync screen's
    // Try Again now calls cancelSync when no phone is present, and the flow
    // relies on that landing back on the "Connect Your iPhone" step — which it
    // does only if cancelSync clears syncStatus off "error". The test above
    // cancels from idle, so it cannot see that. This one starts from the
    // founder's state: sync failed, then the phone went away.
    // Component side: src/components/iphone/__tests__/IPhoneSyncFlow.tryAgain-3463.test.tsx
    it("BACKLOG-3463: cancelSync clears a sync error back to idle", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      // The sync fails...
      act(() => {
        syncErrorCallback?.({ message: "Device disconnected during sync" });
      });
      expect(result.current.syncStatus).toBe("error");
      expect(result.current.error).toBe("Device disconnected during sync");

      // ...and then the cable is pulled, so the retry has nothing to run against.
      act(() => {
        deviceDisconnectedCallback?.();
      });
      expect(result.current.isConnected).toBe(false);
      expect(result.current.syncStatus).toBe("error");

      await act(async () => {
        await result.current.cancelSync("progress-cancel");
      });

      // IPhoneSyncFlow's `view` resolves to its `connection` default only when
      // all four of these hold.
      expect(result.current.syncStatus).toBe("idle");
      expect(result.current.error).toBeNull();
      expect(result.current.progress).toBeNull();
      expect(result.current.syncLocked).toBe(false);
    });

    it("should handle cancel error gracefully", async () => {
      const syncApi = setupSyncApiMock();
      syncApi.cancel.mockRejectedValue(new Error("Cancel failed"));
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      // Should not throw
      await act(async () => {
        await result.current.cancelSync("progress-cancel");
      });

      // BACKLOG-2333: still reset to clean idle even if the cancel IPC rejects.
      expect(result.current.syncStatus).toBe("idle");
    });

    // BACKLOG-2333: A completion IPC event that arrives AFTER cancel must not
    // flip the clean idle reset to "complete" (the 2328 root-cause fall-through).
    it("should stay idle when a late storage-complete event arrives after cancel", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      // Simulate an active sync in progress
      syncStateRef.isActive = true;

      await act(async () => {
        await result.current.cancelSync("progress-cancel");
      });

      expect(result.current.syncStatus).toBe("idle");

      // A storage-complete event fires late (was in flight when cancel was clicked)
      act(() => {
        storageCompleteCallback?.({ messagesStored: 500, contactsStored: 50, duration: 5000 });
      });

      // Must remain idle — NOT flip to "complete"
      expect(result.current.syncStatus).toBe("idle");
    });

    // BACKLOG-2333: Same guard for the onComplete extraction event.
    it("should ignore a late sync-complete event after cancel (stays idle)", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      syncStateRef.isActive = true;

      await act(async () => {
        await result.current.cancelSync("progress-cancel");
      });

      act(() => {
        syncCompleteCallback?.({ success: true, messageCount: 100, contactCount: 10 });
      });

      expect(result.current.syncStatus).toBe("idle");
    });

    // BACKLOG-2333: After cancel, the status-poll reconnect must NOT revive the
    // sync. The main process kills the backup synchronously on cancel, so
    // getUnifiedStatus reports not-running (the default mock) — a subsequent poll
    // must leave syncStatus at "idle" and not repopulate progress. This locks in
    // the verified main-process behavior (no reconnect/resurrection post-cancel).
    it("should stay idle after cancel when a later poll reports not-running", async () => {
      const syncApi = setupSyncApiMock();
      // Default mock already returns isAnyOperationRunning: false.
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      syncStateRef.isActive = true;

      await act(async () => {
        await result.current.cancelSync("progress-cancel");
      });

      expect(result.current.syncStatus).toBe("idle");

      // A poll cycle runs (checkSyncStatus): not-running → no reconnect.
      await act(async () => {
        await result.current.checkSyncStatus();
        await Promise.resolve();
      });

      expect(result.current.syncStatus).toBe("idle");
      expect(result.current.progress).toBeNull();
    });
  });

  describe("checkSyncStatus", () => {
    it("should update sync lock state", async () => {
      const syncApi = setupSyncApiMock();
      syncApi.getUnifiedStatus.mockResolvedValue({
        isAnyOperationRunning: true,
        currentOperation: "backup",
      });
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      // Initial check happens on mount, advance timers
      await act(async () => {
        jest.advanceTimersByTime(100);
        await Promise.resolve();
      });

      expect(result.current.syncLocked).toBe(true);
      expect(result.current.lockReason).toBe("backup");
    });

    it("should poll sync status periodically", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      renderHook(() => useIPhoneSync());

      // Initial call
      expect(syncApi.getUnifiedStatus).toHaveBeenCalledTimes(1);

      // After 5 seconds
      await act(async () => {
        jest.advanceTimersByTime(5000);
        await Promise.resolve();
      });

      expect(syncApi.getUnifiedStatus).toHaveBeenCalledTimes(2);

      // After another 5 seconds
      await act(async () => {
        jest.advanceTimersByTime(5000);
        await Promise.resolve();
      });

      expect(syncApi.getUnifiedStatus).toHaveBeenCalledTimes(3);
    });

    it("should handle missing getUnifiedStatus gracefully", async () => {
      const syncApi = setupSyncApiMock();
      delete (syncApi as any).getUnifiedStatus;
      (window as any).api = { sync: syncApi };

      const { result } = renderHook(() => useIPhoneSync());

      // Should not throw
      await act(async () => {
        await result.current.checkSyncStatus();
      });

      expect(result.current.syncLocked).toBe(false);
    });
  });

  describe("device disconnect during sync", () => {
    it("should set error when disconnected during backup phase", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      // Connect and start sync
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      await act(async () => {
        await result.current.startSync();
      });

      // Set phase to backing_up
      act(() => {
        syncProgressCallback?.({ phase: "backup", overallProgress: 50 });
      });

      // Disconnect during backup
      act(() => {
        deviceDisconnectedCallback?.();
      });

      expect(result.current.syncStatus).toBe("error");
      expect(result.current.error).toBe("Device disconnected during sync");
    });

    it("BACKLOG-3885: tells the orchestrator the stop was a device disconnect (typed errorKind)", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };
      const completeSpy = jest.spyOn(syncOrchestrator, "completeExternalSync").mockImplementation(() => undefined);
      // The hook defers the orchestrator call with queueMicrotask, which the
      // suite's fake timers hold back.
      jest.useRealTimers();

      const { result } = renderHook(() => useIPhoneSync());
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });
      await act(async () => {
        await result.current.startSync();
      });
      act(() => {
        syncProgressCallback?.({ phase: "backup", overallProgress: 50 });
      });
      await act(async () => {
        deviceDisconnectedCallback?.();
        for (let i = 0; i < 5; i++) await Promise.resolve();
      });

      expect(completeSpy).toHaveBeenCalledWith("iphone", {
        status: "error",
        error: "Device disconnected during sync",
        errorKind: "device_disconnected",
      });
      completeSpy.mockRestore();
    });

    it("should not set error when disconnected during safe phase", async () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi, backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) } };

      const { result } = renderHook(() => useIPhoneSync());

      // Connect and start sync
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });

      await act(async () => {
        await result.current.startSync();
      });

      // Set phase to extracting (safe to disconnect)
      act(() => {
        syncProgressCallback?.({ phase: "parsing-messages", overallProgress: 70 });
      });

      // Disconnect during extraction
      act(() => {
        deviceDisconnectedCallback?.();
      });

      // Should still be syncing, not error
      expect(result.current.syncStatus).toBe("syncing");
      expect(result.current.error).toBeNull();
    });
  });

  // BACKLOG-3953: main sends tools-blocked (Windows) when an iPhone tool never started.
  // This listener is the renderer caller of `device:tools-blocked`.
  describe("tools-blocked user error (BACKLOG-3953)", () => {
    it("shows main's restore steps, never the install-iTunes text", () => {
      let blockedCallback: ((d: { userError: { title: string; description: string; actionSuggestion: string; code: string } }) => void) | null = null;
      (window as any).api = {
        device: {
          startDetection: jest.fn(),
          stopDetection: jest.fn(),
          onConnected: jest.fn(() => jest.fn()),
          onDisconnected: jest.fn(() => jest.fn()),
          onToolsMissing: jest.fn(() => jest.fn()),
          onToolsBlocked: jest.fn((cb: typeof blockedCallback) => {
            blockedCallback = cb;
            return jest.fn();
          }),
          onToolsAvailable: jest.fn(() => jest.fn()),
        },
        backup: {
          start: jest.fn(),
          startWithPassword: jest.fn(),
          cancel: jest.fn(),
          onProgress: jest.fn(() => jest.fn()),
          onError: jest.fn(() => jest.fn()),
          checkStatus: jest.fn().mockResolvedValue({ success: true, lastSyncTime: null }),
        },
      };
      setMockPlatform("windows");
      const { result } = renderHook(() => useIPhoneSync());
      const userError = {
        code: "SECURITY_SOFTWARE_BLOCKED",
        title: "Your antivirus blocked Keepr's iPhone tools",
        description: "d",
        actionSuggestion: "1. a\nIf this keeps happening, contact support.",
      };
      act(() => {
        blockedCallback?.({ userError });
      });
      expect(result.current.userError).toEqual(userError);
      expect(result.current.userError?.actionSuggestion).not.toMatch(/iTunes/);
    });
  });

  // BACKLOG-1702: tools-missing prompt must be platform-correct.
  // On macOS it should point at libimobiledevice (brew); on Windows it should
  // keep the existing iTunes / Microsoft Store guidance.
  describe("tools-missing user error (BACKLOG-1702)", () => {
    let toolsMissingCallback: (() => void) | null = null;

    beforeEach(() => {
      toolsMissingCallback = null;
      (window as any).api = {
        device: {
          startDetection: jest.fn(),
          stopDetection: jest.fn(),
          onConnected: jest.fn(() => jest.fn()),
          onDisconnected: jest.fn(() => jest.fn()),
          onToolsMissing: jest.fn((cb: () => void) => {
            toolsMissingCallback = cb;
            return jest.fn();
          }),
          onToolsAvailable: jest.fn(() => jest.fn()),
        },
        backup: {
          start: jest.fn(),
          startWithPassword: jest.fn(),
          cancel: jest.fn(),
          onProgress: jest.fn(() => jest.fn()),
          onError: jest.fn(() => jest.fn()),
          checkStatus: jest.fn().mockResolvedValue({ success: true, lastSyncTime: null }),
        },
      };
    });

    it("suggests `brew install libimobiledevice` on macOS", () => {
      setMockPlatform("macos");

      const { result } = renderHook(() => useIPhoneSync());

      act(() => {
        toolsMissingCallback?.();
      });

      expect(result.current.userError).not.toBeNull();
      expect(result.current.userError?.code).toBe("MISSING_DRIVERS");
      expect(result.current.userError?.title).toBe("iPhone sync tools not installed");
      expect(result.current.userError?.description).toMatch(/libimobiledevice/i);
      expect(result.current.userError?.actionSuggestion).toMatch(/brew install libimobiledevice/i);
      expect(result.current.userError?.actionSuggestion).not.toMatch(/Microsoft Store/i);
    });

    it("keeps Microsoft Store / iTunes guidance on Windows", () => {
      setMockPlatform("windows");

      const { result } = renderHook(() => useIPhoneSync());

      act(() => {
        toolsMissingCallback?.();
      });

      expect(result.current.userError).not.toBeNull();
      expect(result.current.userError?.code).toBe("MISSING_DRIVERS");
      expect(result.current.userError?.title).toBe("Apple drivers not installed");
      expect(result.current.userError?.actionSuggestion).toMatch(/Microsoft Store/i);
      expect(result.current.userError?.actionSuggestion).not.toMatch(/brew/i);
    });

    // BACKLOG-1919: Regression guard — the renderer has no `process` global
    // under contextIsolation, so this platform branch must never reference it.
    it("does not reference `process` in the renderer source", () => {
      const fs = require("fs");
      const path = require("path");
      const source = fs.readFileSync(
        path.resolve(__dirname, "../useIPhoneSync.ts"),
        "utf-8",
      );
      const codeOnly = source.replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
      expect(codeOnly).not.toMatch(/\bprocess\s*\./);
    });
  });

  // BACKLOG-1706: detection/polling must be gated on the `enabled` flag.
  // BACKLOG-1773: sync-family invokes must degrade gracefully (single warn +
  // exponential backoff, no unhandled rejections).
  describe("enablement gating + graceful degradation (BACKLOG-1706/1773)", () => {
    it("does no detection or polling when disabled", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      renderHook(({ enabled }) => useIPhoneSync(enabled), {
        initialProps: { enabled: false },
      });

      expect(syncApi.startDetection).not.toHaveBeenCalled();
      expect(syncApi.onDeviceConnected).not.toHaveBeenCalled();
      expect(syncApi.getUnifiedStatus).not.toHaveBeenCalled();

      // Advancing time must not kick off polling either.
      act(() => {
        jest.advanceTimersByTime(60000);
      });
      expect(syncApi.getUnifiedStatus).not.toHaveBeenCalled();
    });

    it("starts detection live when enabled flips true and stops when it flips false", () => {
      const syncApi = setupSyncApiMock();
      (window as any).api = { sync: syncApi };

      const { rerender } = renderHook(({ enabled }) => useIPhoneSync(enabled), {
        initialProps: { enabled: false },
      });
      expect(syncApi.startDetection).not.toHaveBeenCalled();

      rerender({ enabled: true });
      expect(syncApi.startDetection).toHaveBeenCalled();

      rerender({ enabled: false });
      expect(syncApi.stopDetection).toHaveBeenCalled();
    });

    it("swallows a fire-and-forget startDetection rejection into a warn (no unhandled rejection)", async () => {
      const syncApi = setupSyncApiMock();
      syncApi.startDetection.mockRejectedValue(new Error("No handler registered"));
      (window as any).api = { sync: syncApi };

      // Must not throw during render/effect despite the rejected invoke.
      expect(() => renderHook(() => useIPhoneSync())).not.toThrow();

      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });

      const detectionWarns = consoleWarnSpy.mock.calls.filter(
        (c) => typeof c[0] === "string" && c[0].includes("startDetection failed"),
      );
      expect(detectionWarns.length).toBeGreaterThanOrEqual(1);
    });

    it("emits a single warn and backs off (not every 5s) when the status poll keeps failing", async () => {
      const syncApi = setupSyncApiMock();
      syncApi.getUnifiedStatus.mockRejectedValue(new Error("No handler registered"));
      (window as any).api = { sync: syncApi };

      renderHook(() => useIPhoneSync());

      // Drive several backed-off cycles (5s → 10s → 20s → 40s → 60s cap).
      await act(async () => {
        await jest.advanceTimersByTimeAsync(5000);
        await jest.advanceTimersByTimeAsync(10000);
        await jest.advanceTimersByTimeAsync(20000);
        await jest.advanceTimersByTimeAsync(40000);
        await jest.advanceTimersByTimeAsync(60000);
      });

      const backoffWarns = consoleWarnSpy.mock.calls.filter(
        (c) => typeof c[0] === "string" && c[0].includes("backing off polling"),
      );
      // Exactly one warn for the whole failing streak, not one per poll.
      expect(backoffWarns).toHaveLength(1);
    });

    it("resets the backoff after a successful check so a later failure warns again", async () => {
      const syncApi = setupSyncApiMock();
      // Initial check + first tick fail, then recover.
      syncApi.getUnifiedStatus
        .mockRejectedValueOnce(new Error("No handler")) // initial immediate check
        .mockRejectedValueOnce(new Error("No handler")) // tick 1 → single warn
        .mockResolvedValue({ isAnyOperationRunning: false, currentOperation: null });
      (window as any).api = { sync: syncApi };

      renderHook(() => useIPhoneSync());

      await act(async () => {
        await jest.advanceTimersByTimeAsync(5000); // tick1 fails → warn #1, backoff→10s
        await jest.advanceTimersByTimeAsync(10000); // tick2 succeeds → streak resets, delay→5s
      });

      // Now start failing again; because the streak reset, a new warn should fire.
      syncApi.getUnifiedStatus.mockRejectedValue(new Error("No handler again"));
      await act(async () => {
        await jest.advanceTimersByTimeAsync(5000); // tick3 fails → warn #2
      });

      const backoffWarns = consoleWarnSpy.mock.calls.filter(
        (c) => typeof c[0] === "string" && c[0].includes("backing off polling"),
      );
      expect(backoffWarns.length).toBeGreaterThanOrEqual(2);
    });
  });

  // BACKLOG-1919: Apple-driver recovery path. When no device is detected on
  // Windows AND drivers.checkApple() reports the driver is not installed, the
  // hook must surface driverMissing (so the Connect-iPhone screen offers an
  // inline install) and recoverInstallDriver must call installApple + re-check.
  describe("Apple driver recovery (BACKLOG-1919)", () => {
    const setupDriverMocks = (opts: {
      isInstalledSeq: boolean[];
      installResult?: { success: boolean; cancelled?: boolean; error?: string | null };
    }) => {
      const checkApple = jest.fn();
      opts.isInstalledSeq.forEach((v) =>
        checkApple.mockResolvedValueOnce({ isInstalled: v, serviceRunning: v }),
      );
      // Any calls beyond the sequence resolve to the last value.
      checkApple.mockResolvedValue({
        isInstalled: opts.isInstalledSeq[opts.isInstalledSeq.length - 1] ?? false,
        serviceRunning: false,
      });
      const installApple = jest
        .fn()
        .mockResolvedValue(opts.installResult ?? { success: true });

      (window as any).api = {
        device: {
          startDetection: jest.fn(),
          stopDetection: jest.fn(),
          onConnected: jest.fn(() => jest.fn()),
          onDisconnected: jest.fn(() => jest.fn()),
        },
        drivers: { checkApple, installApple },
      };
      return { checkApple, installApple };
    };

    it("sets driverMissing when driver absent + no device on Windows", async () => {
      setMockPlatform("windows");
      const { checkApple } = setupDriverMocks({ isInstalledSeq: [false] });

      const { result } = renderHook(() => useIPhoneSync(true));

      await act(async () => {
        await Promise.resolve();
      });

      expect(checkApple).toHaveBeenCalled();
      expect(result.current.driverMissing).toBe(true);
      // This is the exact signal the Connect-iPhone screen's inline-install
      // recovery card renders on — confirms the render condition is true
      // once usePlatform() correctly reports Windows.
    });

    // BACKLOG-3363: Windows on ARM checks through the Apple Devices route
    // (main's real status shapes: useIPhoneSync.windowsArm64-3363.test.ts).
    it("Windows on ARM: the check runs and records the Apple Devices state", async () => {
      setMockPlatform("windows");
      const { checkApple } = setupDriverMocks({ isInstalledSeq: [false] });
      (window as any).api.system = { isWindowsArm64: true };

      const { result } = renderHook(() => useIPhoneSync(true));

      await act(async () => {
        await Promise.resolve();
      });

      expect(checkApple).toHaveBeenCalled();
      expect(result.current.driverMissing).toBe(true);
      expect(result.current.appleDevicesState).toBe("not-installed");
    });

    // BACKLOG-1919 (scope b): startSync's first-sync recovery nudge. Before
    // running full diagnostics, on Windows with no device connected, if the
    // Apple driver is absent it must surface DRIVER_ABSENT_GUIDANCE instead of
    // a generic "No device connected" error.
    it("startSync surfaces DRIVER_ABSENT_GUIDANCE on Windows when no device + driver absent", async () => {
      setMockPlatform("windows");
      setupDriverMocks({ isInstalledSeq: [false] });

      const { result } = renderHook(() => useIPhoneSync(true));

      await act(async () => {
        await Promise.resolve();
      });

      await act(async () => {
        await result.current.startSync();
      });

      expect(result.current.driverMissing).toBe(true);
      expect(result.current.userError?.code).toBe("DRIVER_ABSENT_RECOVERY");
      expect(result.current.error).toBe(
        "Apple Mobile Device Support isn't installed",
      );
    });

    it("does NOT set driverMissing when the driver is installed", async () => {
      setMockPlatform("windows");
      setupDriverMocks({ isInstalledSeq: [true] });

      const { result } = renderHook(() => useIPhoneSync(true));

      await act(async () => {
        await Promise.resolve();
      });

      expect(result.current.driverMissing).toBe(false);
    });

    it("does NOT run the driver check on macOS", async () => {
      setMockPlatform("macos");
      const { checkApple } = setupDriverMocks({ isInstalledSeq: [false] });

      renderHook(() => useIPhoneSync(true));

      await act(async () => {
        await Promise.resolve();
      });

      expect(checkApple).not.toHaveBeenCalled();
    });

    it("recoverInstallDriver installs then re-checks and clears driverMissing", async () => {
      setMockPlatform("windows");
      // First check (mount) → absent; re-check after install → installed.
      const { installApple } = setupDriverMocks({
        isInstalledSeq: [false, true],
        installResult: { success: true },
      });

      const { result } = renderHook(() => useIPhoneSync(true));

      await act(async () => {
        await Promise.resolve();
      });
      expect(result.current.driverMissing).toBe(true);

      await act(async () => {
        await result.current.recoverInstallDriver();
      });

      expect(installApple).toHaveBeenCalledTimes(1);
      expect(result.current.driverMissing).toBe(false);
      expect(result.current.installDriverStatus).toBe("idle");
    });

    it("surfaces an error when the install is cancelled", async () => {
      setMockPlatform("windows");
      const { installApple } = setupDriverMocks({
        isInstalledSeq: [false],
        installResult: { success: false, cancelled: true },
      });

      const { result } = renderHook(() => useIPhoneSync(true));
      await act(async () => {
        await Promise.resolve();
      });

      await act(async () => {
        await result.current.recoverInstallDriver();
      });

      expect(installApple).toHaveBeenCalled();
      expect(result.current.installDriverStatus).toBe("error");
      expect(result.current.installDriverError).toMatch(/cancelled/i);
      // Still missing so the recovery button stays available.
      expect(result.current.driverMissing).toBe(true);
    });
  });

  /**
   * BACKLOG-3416: the transferred-bytes readout's unit is a property of the SYNC.
   *
   * It is decided here, on the first non-zero byte count, floored at MB, and
   * carried on `progress.displayUnitIndex` for the rest of that sync. It lives on
   * the hook's state (not in SyncProgress) so it survives the modal unmounting on
   * minimize — see IPhoneSyncModal.unitAcrossReopen-3416.test.tsx for that path.
   *
   * Each test is aimed at a specific wrong implementation:
   *   climb sweep          -> deciding again on every sample (the shipped flip)
   *   first file is small  -> no MB floor (a whole sync reads in KB)
   *   zero does not decide -> deciding before bytes move (pins a GB sync to MB)
   *   passcode events      -> a same-sync progress writer that drops the unit
   *   Cancel / Continue /
   *   Try Again -> a unit that bleeds into the NEXT sync
   */
  describe("BACKLOG-3416: the transferred-bytes unit is decided once per sync", () => {
    const KiB = 1024;
    const MiB = 1024 * KiB;
    const GiB = 1024 * MiB;
    const MB = 2;
    const GB = 3;

    const connectDevice = async () => {
      const syncApi = setupSyncApiMock();
      (window as unknown as { api: unknown }).api = {
        sync: syncApi,
        backup: { checkStatus: jest.fn().mockResolvedValue({ success: true }) },
      };
      const hook = renderHook(() => useIPhoneSync());
      await act(async () => {
        deviceConnectedCallback?.(mockDevice);
        await Promise.resolve();
      });
      return hook;
    };

    type Hook = Awaited<ReturnType<typeof connectDevice>>;

    const startSync = async ({ result }: Hook) => {
      await act(async () => {
        await result.current.startSync();
      });
      expect(result.current.syncStatus).toBe("syncing");
    };

    /** A backup progress event, shaped as deviceSyncOrchestrator.ts emits it. */
    const transfer = (bytesTransferred: number | undefined) => {
      act(() => {
        syncProgressCallback?.({
          phase: "backup",
          overallProgress: 10,
          message: "Transferring...",
          backupProgress: { bytesTransferred, filesTransferred: 12 },
        });
      });
    };

    const unit = ({ result }: Hook) => result.current.progress?.displayUnitIndex;

    it("decides on the first non-zero sample and holds it as the count climbs past 1 GiB", async () => {
      const hook = await connectDevice();
      await startSync(hook);

      transfer(500 * MiB);
      expect(unit(hook)).toBe(MB);

      // Sweep the boundary rather than sampling either side of it.
      for (const bytes of [700 * MiB, 1023 * MiB, GiB - 1, GiB, GiB + 1, 2 * GiB, 9 * GiB]) {
        transfer(bytes);
        expect(hook.result.current.progress?.bytesProcessed).toBe(bytes);
        expect(unit(hook)).toBe(MB);
      }
    });

    it("floors the decision at MB when the first completed file is only a few KB", async () => {
      const hook = await connectDevice();
      await startSync(hook);

      // The live counter advances a whole file at a time; the first is small.
      transfer(8 * KiB);
      expect(unit(hook)).toBe(MB);

      for (const bytes of [900 * KiB, 5 * MiB, GiB, 6 * GiB]) {
        transfer(bytes);
        expect(unit(hook)).toBe(MB);
      }
    });

    it("does not decide on zero — a first real sample of 2 GiB gets GB", async () => {
      const hook = await connectDevice();
      await startSync(hook);

      transfer(undefined);
      expect(unit(hook)).toBeUndefined();
      transfer(0);
      expect(unit(hook)).toBeUndefined();

      transfer(2 * GiB);
      expect(unit(hook)).toBe(GB);
      transfer(9 * GiB);
      expect(unit(hook)).toBe(GB);
    });

    it("carries the unit through the passcode events of the same sync", async () => {
      const hook = await connectDevice();
      await startSync(hook);

      transfer(8 * KiB);
      expect(unit(hook)).toBe(MB);

      act(() => {
        waitingForPasscodeCallback?.();
      });
      expect(unit(hook)).toBe(MB);

      act(() => {
        passcodeEnteredCallback?.();
      });
      expect(unit(hook)).toBe(MB);

      transfer(2 * GiB);
      expect(unit(hook)).toBe(MB);
    });

    it("a new sync after Cancel picks its own unit", async () => {
      const hook = await connectDevice();
      await startSync(hook);
      transfer(8 * KiB);
      expect(unit(hook)).toBe(MB);

      await act(async () => {
        await hook.result.current.cancelSync("progress-cancel");
      });
      expect(hook.result.current.progress).toBeNull();

      await startSync(hook);
      transfer(2 * GiB);
      expect(unit(hook)).toBe(GB);
    });

    it("a new sync after Continue (dismiss) picks its own unit", async () => {
      const hook = await connectDevice();
      await startSync(hook);
      transfer(8 * KiB);
      expect(unit(hook)).toBe(MB);

      act(() => {
        storageCompleteCallback?.({ messagesStored: 10, contactsStored: 2, duration: 1000 });
      });
      expect(hook.result.current.syncStatus).toBe("complete");

      act(() => {
        hook.result.current.dismissSync();
      });
      expect(hook.result.current.progress).toBeNull();

      await startSync(hook);
      transfer(2 * GiB);
      expect(unit(hook)).toBe(GB);
    });

    it("Try Again after an error picks its own unit — the old progress is still there", async () => {
      const hook = await connectDevice();
      await startSync(hook);
      transfer(8 * KiB);

      act(() => {
        syncErrorCallback?.({ message: "Device disconnected" });
      });
      expect(hook.result.current.syncStatus).toBe("error");
      // Nothing cleared the failed sync's progress: the error view's Try Again
      // calls startSync directly, so startSync alone must start the unit afresh.
      expect(unit(hook)).toBe(MB);

      await startSync(hook);
      transfer(2 * GiB);
      expect(unit(hook)).toBe(GB);
    });

  });
});
