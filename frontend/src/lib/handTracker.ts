import { HandLandmarker, FilesetResolver, type NormalizedLandmark } from "@mediapipe/tasks-vision";

export type TrackerStatus = {
  hands: number;
  mode: "idle" | "spin" | "zoom";
};

type TrackerCallbacks = {
  onRotate: (deltaTheta: number, deltaPhi: number) => void;
  onZoom: (factor: number) => void;
  onStatus: (status: TrackerStatus) => void;
};

export class HandTracker {
  private video: HTMLVideoElement;
  private canvas: HTMLCanvasElement;
  private callbacks: TrackerCallbacks;
  private stream: MediaStream | null = null;
  private landmarker: HandLandmarker | null = null;
  private animationId = 0;
  private running = false;
  private lastPoint: { x: number; y: number } | null = null;

  constructor(video: HTMLVideoElement, canvas: HTMLCanvasElement, callbacks: TrackerCallbacks) {
    this.video = video;
    this.canvas = canvas;
    this.callbacks = callbacks;
  }

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "user", width: 208, height: 156 },
      audio: false,
    });
    this.video.srcObject = this.stream;
    await this.video.play();

    const vision = await FilesetResolver.forVisionTasks(
      "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.22-rc.20250304/wasm",
    );
    this.landmarker = await HandLandmarker.createFromOptions(vision, {
      baseOptions: {
        modelAssetPath:
          "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
        delegate: "GPU",
      },
      runningMode: "VIDEO",
      numHands: 2,
    });

    this.running = true;
    this.processFrame();
  }

  stop() {
    this.running = false;
    cancelAnimationFrame(this.animationId);
    this.lastPoint = null;
    if (this.stream) {
      this.stream.getTracks().forEach((track) => track.stop());
      this.stream = null;
    }
    this.video.srcObject = null;
    const context = this.canvas.getContext("2d");
    context?.clearRect(0, 0, this.canvas.width, this.canvas.height);
    this.callbacks.onStatus({ hands: 0, mode: "idle" });
  }

  private processFrame = () => {
    if (!this.running || !this.landmarker) return;
    this.animationId = requestAnimationFrame(this.processFrame);

    const now = performance.now();
    const result = this.landmarker.detectForVideo(this.video, now);
    const context = this.canvas.getContext("2d");
    if (!context) return;

    context.clearRect(0, 0, this.canvas.width, this.canvas.height);
    context.strokeStyle = "#00e5ff";
    context.fillStyle = "#00e5ff";
    context.lineWidth = 1.5;

    for (const landmarks of result.landmarks) {
      this.drawLandmarks(context, landmarks);
    }

    if (result.landmarks.length === 1) {
      const palm = result.landmarks[0][9];
      const point = { x: palm.x, y: palm.y };
      if (this.lastPoint) {
        this.callbacks.onRotate(
          (point.x - this.lastPoint.x) * 5,
          (point.y - this.lastPoint.y) * 5,
        );
      }
      this.lastPoint = point;
      this.callbacks.onStatus({ hands: 1, mode: "spin" });
    } else if (result.landmarks.length === 2) {
      const left = result.landmarks[0][9];
      const right = result.landmarks[1][9];
      const distance = Math.hypot(left.x - right.x, left.y - right.y);
      if (distance > 0.03) {
        this.callbacks.onZoom(distance > 0.42 ? 0.97 : 1.03);
      }
      this.lastPoint = null;
      this.callbacks.onStatus({ hands: 2, mode: "zoom" });
    } else {
      this.lastPoint = null;
      this.callbacks.onStatus({ hands: 0, mode: "idle" });
    }
  };

  private drawLandmarks(context: CanvasRenderingContext2D, landmarks: NormalizedLandmark[]) {
    for (const landmark of landmarks) {
      context.beginPath();
      context.arc(landmark.x * this.canvas.width, landmark.y * this.canvas.height, 2, 0, Math.PI * 2);
      context.fill();
    }
  }
}