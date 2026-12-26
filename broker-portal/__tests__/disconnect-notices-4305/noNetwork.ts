/**
 * Makes every outgoing connection of a suite fail, and the suite with it (BACKLOG-4305). The portal's jest runs without the
 * repository's network guard (jest.config.js), and these suites are about code that sends e-mail.
 * http, https, tls and fetch all end in net.Socket.prototype.connect.
 */
import net from 'node:net';

export function forbidNetwork(): { attempts: () => number; reset: () => void } {
  const real = net.Socket.prototype.connect;
  let attempts = 0;
  beforeAll(() => {
    net.Socket.prototype.connect = function refuse(): never {
      attempts += 1;
      throw new Error('a test tried to open a network connection');
    } as unknown as typeof real;
  });
  afterEach(() => expect(attempts).toBe(0));
  afterAll(() => {
    net.Socket.prototype.connect = real;
  });
  return { attempts: () => attempts, reset: () => void (attempts = 0) };
}
