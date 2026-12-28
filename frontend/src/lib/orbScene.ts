/** orbScene.ts - amber reactor orb: hot core, light rays, tilted arcs, particle sphere. */
import * as THREE from "three";

/** 0..1 loudness of the assistant voice; drives the orb. */
export const voiceLevel = { value: 0 };

export interface OrbSceneApi {
  rotateBy(dTheta: number, dPhi: number): void;
  zoomBy(factor: number): void;
  dispose(): void;
}

export function createOrbScene(container: HTMLElement): OrbSceneApi {
  const size = () => [container.clientWidth || window.innerWidth, container.clientHeight || window.innerHeight];
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.setClearColor(0x030303, 1);
  container.appendChild(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100);
  let distance = 11;
  const onResize = () => {
    const [w, h] = size();
    renderer.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  };
  onResize();
  const observer = new ResizeObserver(onResize);
  observer.observe(container);

  const trash: { dispose(): void }[] = [];
  const orb = new THREE.Group();
  scene.add(orb);
  const glow = (opacity: number) => ({ transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false });
  const rnd = (a: number, b: number) => a + Math.random() * (b - a);
  const onSphere = (r: number) => new THREE.Vector3().randomDirection().multiplyScalar(r);

  const dots = (count: number, color: number, px: number, opacity: number, at: () => THREE.Vector3) => {
    const geo = new THREE.BufferGeometry().setFromPoints(Array.from({ length: count }, at));
    const mat = new THREE.PointsMaterial({ color, size: px, ...glow(opacity) });
    const points = new THREE.Points(geo, mat);
    trash.push(geo, mat);
    orb.add(points);
    return points;
  };
  const lines = (color: number, opacity: number, points: THREE.Vector3[]) => {
    const geo = new THREE.BufferGeometry().setFromPoints(points);
    const mat = new THREE.LineBasicMaterial({ color, ...glow(opacity) });
    const segments = new THREE.LineSegments(geo, mat);
    trash.push(geo, mat);
    orb.add(segments);
    return segments;
  };

  // Particle sphere, denser towards the rim
  const outer = dots(3200, 0xff8a1a, 0.035, 0.75, () => onSphere(rnd(2.6, 3.2)));
  const inner = dots(900, 0xffc24a, 0.03, 0.6, () => onSphere(rnd(1.2, 2.4)));

  // Fine web plus long red-orange rays
  lines(0xff7a10, 0.13, Array.from({ length: 220 }, () => [new THREE.Vector3(), onSphere(rnd(1.5, 2.8))]).flat());
  const rays = lines(0xff4a12, 0.85, Array.from({ length: 16 }, (_, i) => {
    const a = (i / 16) * Math.PI * 2 + rnd(-0.1, 0.1);
    const dir = new THREE.Vector3(Math.cos(a), Math.sin(a), rnd(-0.15, 0.15));
    return [dir.clone().multiplyScalar(0.4), dir.multiplyScalar(rnd(2.9, 4))];
  }).flat());

  // Tilted arcs
  const arcs = [2.7, 2.4, 2.1, 1.7, 1.3].map((radius, i) => {
    const geo = new THREE.TorusGeometry(radius, i < 2 ? 0.035 : 0.015, 6, 120, rnd(3.5, 5.8));
    const mat = new THREE.MeshBasicMaterial({ color: 0xffa52a, ...glow(0.7) });
    const arc = new THREE.Mesh(geo, mat);
    arc.rotation.set(rnd(-1.2, 1.2), rnd(-1.2, 1.2), rnd(0, 6));
    trash.push(geo, mat);
    orb.add(arc);
    return arc;
  });

  // Small hot core with a soft halo (kept small so it never washes out the screen)
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 128;
  const g = canvas.getContext("2d")!;
  const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grad.addColorStop(0, "rgba(255,255,220,1)");
  grad.addColorStop(0.18, "rgba(255,225,90,1)");
  grad.addColorStop(0.35, "rgba(255,130,20,0.35)");
  grad.addColorStop(1, "rgba(255,90,0,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  const texture = new THREE.CanvasTexture(canvas);
  const coreMat = new THREE.SpriteMaterial({ map: texture, ...glow(1) });
  const core = new THREE.Sprite(coreMat);
  orb.add(core);
  trash.push(texture, coreMat);

  const clock = new THREE.Clock();
  let raf = 0, yaw = 0, pitch = 0, level = 0;
  const animate = () => {
    raf = requestAnimationFrame(animate);
    const dt = Math.min(clock.getDelta(), 0.05);
    const t = clock.elapsedTime;
    level += (voiceLevel.value - level) * 0.25;
    const speed = 1 + level * 4;
    orb.rotation.set(pitch, yaw, 0);
    orb.scale.setScalar(1 + level * 0.18);
    outer.rotation.y += dt * 0.12 * speed;
    inner.rotation.y -= dt * 0.2 * speed;
    rays.rotation.z += dt * 0.08 * speed;
    arcs.forEach((arc, i) => {
      arc.rotateZ(dt * (0.3 + i * 0.12) * (i % 2 ? -1 : 1) * speed);
      arc.rotateX(dt * 0.08);
    });
    core.scale.setScalar(1.9 + Math.sin(t * 2.2) * 0.08 + level * 0.8);
    camera.position.z = distance / Math.min(1, camera.aspect * 1.2);
    renderer.render(scene, camera);
  };
  animate();

  return {
    rotateBy(dTheta, dPhi) {
      yaw += THREE.MathUtils.clamp(dTheta, -0.25, 0.25);
      pitch = THREE.MathUtils.clamp(pitch + THREE.MathUtils.clamp(dPhi, -0.25, 0.25), -1, 1);
    },
    zoomBy(factor) {
      distance = THREE.MathUtils.clamp(distance * factor, 6, 22);
    },
    dispose() {
      cancelAnimationFrame(raf);
      observer.disconnect();
      trash.forEach((item) => item.dispose());
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}