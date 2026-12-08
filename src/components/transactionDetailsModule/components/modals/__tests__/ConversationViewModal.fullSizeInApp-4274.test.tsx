/**
 * BACKLOG-4274 (L1): clicking a text-message image shows it full size inside
 * the app window. No child window is opened (the main window now denies them).
 *
 * Fixture provenance: the same reply shapes as
 * ConversationViewModal.lazyAttachments-3763.test.tsx (`messages:get-attachments-batch`
 * metadata; `messages:get-attachment-data` success). jsdom has no
 * IntersectionObserver, so the component takes its load-immediately path.
 */
import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { ConversationViewModal } from "../ConversationViewModal";
import type { Message } from "../../../types";

const message: Message = {
  id: "msg-4274-1",
  user_id: "user-4274",
  channel: "imessage",
  body_text: "",
  sent_at: "2026-09-01T12:00:00.000Z",
  direction: "inbound" as const,
  has_attachments: true,
  message_id: "macos-4274-1",
  participants: JSON.stringify({ from: "+14155550100", to: ["me"] }),
  is_false_positive: false,
  created_at: "2026-09-01T12:00:00Z",
} as Message;

const realIO = (window as unknown as { IntersectionObserver?: unknown }).IntersectionObserver;

beforeAll(() => {
  Object.defineProperty(window, "api", {
    value: {
      messages: {
        getMessageAttachmentsBatch: jest.fn(async () => ({
          "macos-4274-1": [
            { id: "att-4274-1", message_id: "macos-4274-1", filename: "IMG_1.jpg", mime_type: "image/jpeg", file_size_bytes: 1024 },
          ],
        })),
        getMessageAttachmentData: jest.fn(async () => ({ success: true, data: "BYTES", mime_type: "image/jpeg" })),
      },
    },
    writable: true,
  });
  delete (window as unknown as { IntersectionObserver?: unknown }).IntersectionObserver;
});

afterAll(() => {
  (window as unknown as { IntersectionObserver?: unknown }).IntersectionObserver = realIO;
});

async function openImage(): Promise<{ open: jest.SpyInstance }> {
  const open = jest.spyOn(window, "open").mockImplementation(() => null);
  render(<ConversationViewModal messages={[message]} phoneNumber="+14155550100" contactName="Test Contact" onClose={jest.fn()} />);
  const img = await screen.findByAltText("IMG_1.jpg");
  expect(screen.queryByTestId("attachment-image-full-size")).toBeNull();
  fireEvent.click(img);
  return { open };
}

describe("ConversationViewModal full-size image (BACKLOG-4274)", () => {
  it("shows the image full size in the app and opens no window", async () => {
    const { open } = await openImage();
    const full = screen.getByTestId("attachment-image-full-size");
    expect(open).not.toHaveBeenCalled();
    expect(full.querySelector("img")).toHaveAttribute("src", "data:image/jpeg;base64,BYTES");
    open.mockRestore();
  });

  it("a click on the full-size view closes it", async () => {
    const { open } = await openImage();
    fireEvent.click(screen.getByTestId("attachment-image-full-size"));
    expect(screen.queryByTestId("attachment-image-full-size")).toBeNull();
    open.mockRestore();
  });

  it("Escape closes only the full-size view: the modal and a listener underneath do not get it", async () => {
    const onClose = jest.fn();
    const underneath = jest.fn();
    window.addEventListener("keydown", underneath);
    try {
      render(<ConversationViewModal messages={[message]} phoneNumber="+14155550100" contactName="Test Contact" onClose={onClose} />);
      fireEvent.click(await screen.findByAltText("IMG_1.jpg"));
      expect(screen.getByTestId("attachment-image-full-size")).toBeInTheDocument();
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.queryByTestId("attachment-image-full-size")).toBeNull();
      expect(underneath).not.toHaveBeenCalled();
      expect(onClose).not.toHaveBeenCalled();
      // With the view closed, Escape is left to whatever is underneath.
      fireEvent.keyDown(window, { key: "Escape" });
      expect(underneath).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener("keydown", underneath);
    }
  });

  it("moves focus into the full-size view when it opens and back to where it was when it closes", async () => {
    render(
      <div>
        <button type="button">outside</button>
        <ConversationViewModal messages={[message]} phoneNumber="+14155550100" contactName="Test Contact" onClose={jest.fn()} />
      </div>,
    );
    const img = await screen.findByAltText("IMG_1.jpg");
    const outside = screen.getByRole("button", { name: "outside" });
    outside.focus();
    fireEvent.click(img);
    const full = screen.getByTestId("attachment-image-full-size");
    expect(document.activeElement).toBe(full);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("attachment-image-full-size")).toBeNull();
    expect(document.activeElement).toBe(outside);
  });
});
