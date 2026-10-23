/** Serialize camera commands so Stop cannot overtake an in-flight Move. */
export class PtzMotion {
  constructor(send, onError = () => {}, renewalMs = 500) {
    this.send = send;
    this.onError = onError;
    this.renewalMs = renewalMs;
    this.intent = null;
    this.timer = null;
    this.queue = Promise.resolve();
  }

  get active() { return this.intent !== null; }

  start(vector) {
    if (this.active) return;
    const intent = {...vector};
    this.intent = intent;
    this.tick(intent);
  }

  tick(intent) {
    this.queue = this.queue.catch(() => {}).then(async () => {
      if (this.intent !== intent) return;
      try {
        await this.send("move", intent);
      } catch (error) {
        if (this.intent === intent) {
          this.intent = null;
          this.onError(error);
        }
        // Even an HTTP failure may have reached the camera. Stop best effort.
        try { await this.send("stop"); } catch (_) { /* camera timeout remains */ }
        return;
      }
      if (this.intent === intent) {
        this.timer = setTimeout(() => this.tick(intent), this.renewalMs);
      }
    });
  }

  stop() {
    clearTimeout(this.timer);
    this.timer = null;
    const hadIntent = this.active;
    this.intent = null;
    if (hadIntent) {
      this.queue = this.queue.catch(() => {}).then(async () => {
        try { await this.send("stop"); } catch (error) { this.onError(error); }
      });
    }
    return this.queue;
  }
}

