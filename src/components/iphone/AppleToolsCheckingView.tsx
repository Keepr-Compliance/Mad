import React from "react";

/**
 * Shown while the first check for Apple's iPhone support runs: onboarding
 * (BACKLOG-3927) and, on Windows on ARM, the Connect screen (BACKLOG-3363).
 */
export function AppleToolsCheckingView(): React.ReactElement {
  return (
    <div className="text-center mb-5" data-testid="apple-tools-checking">
      <div className="w-14 h-14 rounded-full flex items-center justify-center mx-auto mb-3 bg-blue-100">
        <div className="w-6 h-6 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" />
      </div>
      <h1 className="text-xl font-bold text-gray-900 mb-2">Checking System...</h1>
      <p className="text-gray-600">Checking if Apple tools are already installed...</p>
    </div>
  );
}

export default AppleToolsCheckingView;
