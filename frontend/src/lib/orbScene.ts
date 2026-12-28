/**
 * orbScene.ts  -  J.E.S.S.I.C.A. glowing orb (three.js)
 *
 * Look: bright core + banded green inner planet + striated equatorial disk +
 * two glowing meridian rings + cyan particle shell + gold sparkles + starfield
 * + drifting "bokeh" dots, with bloom (glow) when postprocessing is available.
 *
 * API used by JarvisOrb.tsx / handTracker.ts:
 *   createOrbScene(container) -> { rotateBy(dTheta, dPhi), zoomBy(factor), dispose() }
 *
 * TUNING: every knob you are likely to touch is in the CONFIG block below.
 */
import * as THREE from "three";

export interface OrbSceneApi {
  rotateBy(dTheta: number, dPhi: number): void;
  zoomBy(factor: number): void;
  dispose(): void;
}

// ----------------------------------------------------------------- CONFIG
const CONFIG = {
  cameraDistance: 10.5, // default zoom (bigger = orb looks smaller)
  minDistance: 5.5,
  maxDistance: 20,
  autoSpin: 0.2, // idle rotation speed (rad/sec)
  rotateSensitivity: 1.0, // multiplies hand-gesture rotation
  maxRotateStep: 0.25, // clamp per gesture call (rad) so it never whips around
  bloomStrength: 1.15, // glow amount (0 = off)
  bloomRadius: 0.65,
  bloomThreshold: 0.1,
  maxPixelRatio: 1.5, // lower (1) if your laptop struggles
  particleScale: 1.0, // multiply ALL particle sizes (try 0.8 or 1.4)
};

const COLORS = {
  ring: 0x1ff2d6,
  core: 0xf2fffd,
  planet: 0x1fe08c,
  gold: [0xffb61e, 0xffcf3a, 0xff9a1a],
  bokeh: [0x1ff2d6, 0x2f8cff, 0x22e08a, 0x6af7ff],
};

// ---------------------------------------------------------------- helpers
const rand = (a: number, b: number) => a + Math.random() * (b - a);
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

function makeSpriteTexture(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d")!;
  const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  grad.addColorStop(0, "rgba(255,255,255,1)");
  grad.addColorStop(0.3, "rgba(255,255,255,0.8)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  g.fillStyle = grad;
  g.fillRect(0, 0, 64, 64);
  return new THREE.CanvasTexture(c);
}

export function createOrbScene(container: HTMLElement): OrbSceneApi {
  let disposed = false;
  const disposables: { dispose: () => void }[] = [];
  const track = <T extends { dispose: () => void }>(o: T): T => {
    disposables.push(o);
    return o;
  };

  const getSize = () => ({
    w: container.clientWidth || window.innerWidth,
    h: container.clientHeight || window.innerHeight,
  });
  let { w, h } = getSize();

  // ------------------------------------------------ renderer / scene / camera
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
  const pixelRatio = Math.min(window.devicePixelRatio || 1, CONFIG.maxPixelRatio);
  renderer.setPixelRatio(pixelRatio);
  renderer.setSize(w, h);
  renderer.setClearColor(0x02070b, 1);
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(45, w / h, 0.1, 200);
  camera.position.set(0, 0, CONFIG.cameraDistance);

  const sprite = track(makeSpriteTexture());

  // soft round point layer (PointsMaterial + sprite texture)
  const softPoints = (
    positions: Float32Array,
    colors: Float32Array,
    size: number,
    opacity = 1,
    sizeAttenuation = true
  ) => {
    const geo = track(new THREE.BufferGeometry());
    geo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    const mat = track(
      new THREE.PointsMaterial({
        size: size * CONFIG.particleScale,
        map: sprite,
        vertexColors: true,
        transparent: true,
        opacity,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        sizeAttenuation,
      })
    );
    return new THREE.Points(geo, mat);
  };

  const orb = new THREE.Group();
  orb.rotation.x = 0.18;
  scene.add(orb);

  const tmp = new THREE.Color();

  // ------------------------------------------------------------ 1. CORE
  const coreGeo = track(new THREE.IcosahedronGeometry(0.62, 3));
  {
    // lumpy surface like the reference
    const p = coreGeo.attributes.position as THREE.BufferAttribute;
    for (let i = 0; i < p.count; i++) {
      const k = 1 + rand(-0.045, 0.045);
      p.setXYZ(i, p.getX(i) * k, p.getY(i) * k, p.getZ(i) * k);
    }
    p.needsUpdate = true;
  }
  const coreMat = track(new THREE.MeshBasicMaterial({ color: COLORS.core }));
  const core = new THREE.Mesh(coreGeo, coreMat);
  orb.add(core);

  const haloMat = (op: number) =>
    track(
      new THREE.SpriteMaterial({
        map: sprite,
        color: COLORS.ring,
        transparent: true,
        opacity: op,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      })
    );
  const halo1 = new THREE.Sprite(haloMat(0.85));
  halo1.scale.setScalar(3.0);
  const halo2 = new THREE.Sprite(haloMat(0.22));
  halo2.scale.setScalar(6.5);
  orb.add(halo1, halo2);

  // ------------------------------------------- 2. BANDED INNER "PLANET"
  const planet = new THREE.Group();
  planet.rotation.x = 0.35;
  const PLANET_R = 1.35;
  const bandMat = track(
    new THREE.LineBasicMaterial({
      color: COLORS.planet,
      transparent: true,
      opacity: 0.55,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    })
  );
  for (let i = -14; i <= 14; i++) {
    const lat = (i / 15) * (Math.PI / 2);
    const r = Math.cos(lat) * PLANET_R;
    const y = Math.sin(lat) * PLANET_R;
    const pts: THREE.Vector3[] = [];
    for (let s = 0; s < 96; s++) {
      const a = (s / 96) * Math.PI * 2;
      pts.push(new THREE.Vector3(Math.cos(a) * r, y, Math.sin(a) * r));
    }
    const g = track(new THREE.BufferGeometry().setFromPoints(pts));
    planet.add(new THREE.LineLoop(g, bandMat));
  }
  const planetFill = new THREE.Mesh(
    track(new THREE.SphereGeometry(PLANET_R * 0.98, 32, 24)),
    track(
      new THREE.MeshBasicMaterial({
        color: 0x0a6b4a,
        transparent: true,
        opacity: 0.22,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      })
    )
  );
  planet.add(planetFill);
  orb.add(planet);

  // --------------------------------- 3. EQUATORIAL DISK (striated particles)
  const DISK_N = 9000;
  const diskNear = new THREE.Color(0.55, 1.0, 0.95);
  const diskFar = new THREE.Color(0x12c9b4);
  const diskPos = new Float32Array(DISK_N * 3);
  const diskCol = new Float32Array(DISK_N * 3);
  for (let i = 0; i < DISK_N; i++) {
    const groove = Math.floor(Math.random() * 44); // fine concentric lines
    const radius = 1.4 + groove * 0.046 + Math.random() * 0.02;
    const a = Math.random() * Math.PI * 2;
    const thick = 0.05 + radius * 0.02;
    diskPos[i * 3] = Math.cos(a) * radius;
    diskPos[i * 3 + 1] = (Math.random() - 0.5) * thick;
    diskPos[i * 3 + 2] = Math.sin(a) * radius;
    const t = (radius - 1.4) / 2.0;
    tmp.copy(diskNear).lerp(diskFar, clamp(t, 0, 1));
    diskCol[i * 3] = tmp.r;
    diskCol[i * 3 + 1] = tmp.g;
    diskCol[i * 3 + 2] = tmp.b;
  }
  const disk = softPoints(diskPos, diskCol, 0.065, 0.65);
  orb.add(disk);

  // ---------------------------------------- 4. PARTICLE SHELL + INNER CLOUD
  const SHELL_N = 4500;
  const shellPos = new Float32Array(SHELL_N * 3);
  const shellCol = new Float32Array(SHELL_N * 3);
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < SHELL_N; i++) {
    const y = 1 - (i / (SHELL_N - 1)) * 2;
    const rr = Math.sqrt(1 - y * y);
    const th = golden * i;
    const R = 3.25 + rand(-0.14, 0.14);
    shellPos[i * 3] = Math.cos(th) * rr * R;
    shellPos[i * 3 + 1] = y * R;
    shellPos[i * 3 + 2] = Math.sin(th) * rr * R;
    tmp.setHex(Math.random() < 0.12 ? 0xdafff8 : 0x1ff2d6);
    shellCol[i * 3] = tmp.r;
    shellCol[i * 3 + 1] = tmp.g;
    shellCol[i * 3 + 2] = tmp.b;
  }
  const shell = softPoints(shellPos, shellCol, 0.06, 0.9);
  orb.add(shell);

  const CLOUD_N = 1600;
  const cloudPos = new Float32Array(CLOUD_N * 3);
  const cloudCol = new Float32Array(CLOUD_N * 3);
  for (let i = 0; i < CLOUD_N; i++) {
    const dir = new THREE.Vector3(rand(-1, 1), rand(-1, 1), rand(-1, 1)).normalize();
    const R = rand(1.6, 3.1);
    cloudPos[i * 3] = dir.x * R;
    cloudPos[i * 3 + 1] = dir.y * R;
    cloudPos[i * 3 + 2] = dir.z * R;
    tmp.setHex(0x14b89a);
    cloudCol[i * 3] = tmp.r;
    cloudCol[i * 3 + 1] = tmp.g;
    cloudCol[i * 3 + 2] = tmp.b;
  }
  const cloud = softPoints(cloudPos, cloudCol, 0.05, 0.7);
  orb.add(cloud);

  // ------------------------------------------- 5. GOLD SPARKLES (twinkle)
  const SPARK_N = 480;
  const sPos = new Float32Array(SPARK_N * 3);
  const sCol = new Float32Array(SPARK_N * 3);
  const sPhase = new Float32Array(SPARK_N);
  const sSize = new Float32Array(SPARK_N);
  for (let i = 0; i < SPARK_N; i++) {
    const dir = new THREE.Vector3(rand(-1, 1), rand(-1, 1), rand(-1, 1)).normalize();
    const R = rand(1.9, 3.55);
    sPos[i * 3] = dir.x * R;
    sPos[i * 3 + 1] = dir.y * R * 0.95;
    sPos[i * 3 + 2] = dir.z * R;
    tmp.setHex(COLORS.gold[Math.floor(Math.random() * COLORS.gold.length)]);
    sCol[i * 3] = tmp.r;
    sCol[i * 3 + 1] = tmp.g;
    sCol[i * 3 + 2] = tmp.b;
    sPhase[i] = Math.random();
    sSize[i] = rand(0.09, 0.2) * CONFIG.particleScale;
  }
  const sparkGeo = track(new THREE.BufferGeometry());
  sparkGeo.setAttribute("position", new THREE.BufferAttribute(sPos, 3));
  sparkGeo.setAttribute("aColor", new THREE.BufferAttribute(sCol, 3));
  sparkGeo.setAttribute("aPhase", new THREE.BufferAttribute(sPhase, 1));
  sparkGeo.setAttribute("aSize", new THREE.BufferAttribute(sSize, 1));
  const sparkMat = track(
    new THREE.ShaderMaterial({
      uniforms: { uTime: { value: 0 }, uScale: { value: (h * pixelRatio) / 2 } },
      vertexShader: `
        attribute vec3 aColor;
        attribute float aPhase;
        attribute float aSize;
        uniform float uTime;
        uniform float uScale;
        varying vec3 vColor;
        varying float vAlpha;
        void main() {
          vColor = aColor;
          float tw = 0.3 + 0.7 * (0.5 + 0.5 * sin(uTime * 2.2 + aPhase * 6.2831));
          vAlpha = tw;
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          gl_PointSize = aSize * tw * uScale / -mv.z;
          gl_Position = projectionMatrix * mv;
        }`,
      fragmentShader: `
        varying vec3 vColor;
        varying float vAlpha;
        void main() {
          float d = length(gl_PointCoord - vec2(0.5));
          float a = smoothstep(0.5, 0.0, d);
          gl_FragColor = vec4(vColor, a * vAlpha);
        }`,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    })
  );
  const sparkles = new THREE.Points(sparkGeo, sparkMat);
  orb.add(sparkles);

  // ---------------------------------------------- 6. GLOWING MERIDIAN RINGS
  const RING_R = 3.3;
  const makeRing = () => {
    const g = new THREE.Group();
    const layers: [number, number][] = [
      [0.07, 0.95],
      [0.16, 0.2],
      [0.3, 0.07],
    ];
    for (const [tube, op] of layers) {
      g.add(
        new THREE.Mesh(
          track(new THREE.TorusGeometry(RING_R, tube, 12, 192)),
          track(
            new THREE.MeshBasicMaterial({
              color: COLORS.ring,
              transparent: true,
              opacity: op,
              blending: THREE.AdditiveBlending,
              depthWrite: false,
            })
          )
        )
      );
    }
    return g;
  };
  const ringA = makeRing(); // faces the camera
  const ringB = makeRing();
  ringB.rotation.y = Math.PI / 2; // perpendicular meridian
  orb.add(ringA, ringB);

  // ----------------------------------------- 7. STARFIELD + BOKEH DOTS
  const STAR_N = 1100;
  const starPos = new Float32Array(STAR_N * 3);
  const starCol = new Float32Array(STAR_N * 3);
  for (let i = 0; i < STAR_N; i++) {
    const dir = new THREE.Vector3(rand(-1, 1), rand(-1, 1), rand(-1, 1)).normalize();
    const R = rand(12, 38);
    starPos[i * 3] = dir.x * R;
    starPos[i * 3 + 1] = dir.y * R;
    starPos[i * 3 + 2] = dir.z * R;
    const pick = Math.random();
    tmp.setHex(pick < 0.6 ? 0x1ac9b8 : pick < 0.9 ? 0x2f8cff : 0xffcf3a);
    const dim = rand(0.35, 1.0);
    starCol[i * 3] = tmp.r * dim;
    starCol[i * 3 + 1] = tmp.g * dim;
    starCol[i * 3 + 2] = tmp.b * dim;
  }
  const stars = softPoints(starPos, starCol, 2.4, 0.9, false);
  scene.add(stars);

  const bokeh: { s: THREE.Sprite; base: THREE.Vector3; ph: number; sp: number }[] = [];
  for (let i = 0; i < 16; i++) {
    const mat = track(
      new THREE.SpriteMaterial({
        map: sprite,
        color: COLORS.bokeh[Math.floor(Math.random() * COLORS.bokeh.length)],
        transparent: true,
        opacity: rand(0.35, 0.85),
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      })
    );
    const s = new THREE.Sprite(mat);
    const base = new THREE.Vector3(rand(-9, 9), rand(-5, 5), rand(-6, 3));
    s.position.copy(base);
    s.scale.setScalar(rand(0.12, 0.5));
    scene.add(s);
    bokeh.push({ s, base, ph: Math.random() * 6.28, sp: rand(0.15, 0.4) });
  }

  // --------------------------------------------- optional bloom (glow)
  // Loaded lazily; if anything fails the scene still renders (without bloom).
  let composer: any = null;
  let bloomPass: any = null;
  if (CONFIG.bloomStrength > 0) {
    (async () => {
      try {
        const [{ EffectComposer }, { RenderPass }, { UnrealBloomPass }, { OutputPass }] =
          await Promise.all([
            import("three/examples/jsm/postprocessing/EffectComposer.js"),
            import("three/examples/jsm/postprocessing/RenderPass.js"),
            import("three/examples/jsm/postprocessing/UnrealBloomPass.js"),
            import("three/examples/jsm/postprocessing/OutputPass.js"),
          ]);
        if (disposed) return;
        const c = new EffectComposer(renderer);
        c.setSize(w, h);
        c.addPass(new RenderPass(scene, camera));
        bloomPass = new UnrealBloomPass(
          new THREE.Vector2(w / 2, h / 2), // half-res bloom = much cheaper
          CONFIG.bloomStrength,
          CONFIG.bloomRadius,
          CONFIG.bloomThreshold
        );
        c.addPass(bloomPass);
        c.addPass(new OutputPass());
        composer = c;
      } catch (err) {
        console.warn("[orbScene] bloom unavailable, rendering without glow:", err);
      }
    })();
  }

  // ------------------------------------------------- interaction state
  let yawTarget = 0;
  let pitchTarget = 0;
  let yawCur = 0;
  let pitchCur = 0;
  let autoYaw = 0;
  let distTarget = CONFIG.cameraDistance;
  let distCur = CONFIG.cameraDistance;

  // ------------------------------------------------------------- resize
  const onResize = () => {
    ({ w, h } = getSize());
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h);
    if (composer) composer.setSize(w, h);
    if (bloomPass) bloomPass.resolution.set(w / 2, h / 2);
    sparkMat.uniforms.uScale.value = (h * pixelRatio) / 2;
  };
  window.addEventListener("resize", onResize);
  let ro: ResizeObserver | null = null;
  if (typeof ResizeObserver !== "undefined") {
    ro = new ResizeObserver(onResize);
    ro.observe(container);
  }

  // --------------------------------------------------------------- loop
  const clock = new THREE.Clock();
  let raf = 0;
  const animate = () => {
    if (disposed) return;
    raf = requestAnimationFrame(animate);
    const dt = Math.min(clock.getDelta(), 0.05);
    const t = clock.elapsedTime;

    // smooth gesture / zoom
    const k = 1 - Math.exp(-dt * 8);
    yawCur += (yawTarget - yawCur) * k;
    pitchCur += (pitchTarget - pitchCur) * k;
    distCur += (distTarget - distCur) * k;
    autoYaw += dt * CONFIG.autoSpin;

    orb.rotation.y = autoYaw + yawCur;
    orb.rotation.x = 0.18 + pitchCur;
    camera.position.z = distCur;

    // layers move at slightly different speeds -> depth
    planet.rotation.y -= dt * 0.35;
    disk.rotation.y += dt * 0.28;
    shell.rotation.y -= dt * 0.05;
    cloud.rotation.y += dt * 0.08;
    sparkles.rotation.y += dt * 0.04;
    ringA.rotation.x = Math.sin(t * 0.35) * 0.12;
    ringB.rotation.x = Math.cos(t * 0.3) * 0.12;

    // breathing core + halos
    const pulse = 1 + Math.sin(t * 2.2) * 0.06;
    core.scale.setScalar(pulse);
    halo1.scale.setScalar(3.0 * pulse);
    halo2.scale.setScalar(6.5 + Math.sin(t * 1.3) * 0.35);

    sparkMat.uniforms.uTime.value = t;
    stars.rotation.y += dt * 0.006;
    for (const b of bokeh) {
      b.s.position.set(
        b.base.x + Math.sin(t * b.sp + b.ph) * 0.5,
        b.base.y + Math.cos(t * b.sp * 0.8 + b.ph) * 0.4,
        b.base.z
      );
    }

    if (composer) composer.render();
    else renderer.render(scene, camera);
  };
  animate();

  // ---------------------------------------------------------------- API
  return {
    rotateBy(dTheta: number, dPhi: number) {
      yawTarget += clamp(dTheta * CONFIG.rotateSensitivity, -CONFIG.maxRotateStep, CONFIG.maxRotateStep);
      pitchTarget = clamp(
        pitchTarget + clamp(dPhi * CONFIG.rotateSensitivity, -CONFIG.maxRotateStep, CONFIG.maxRotateStep),
        -1.0,
        1.0
      );
    },
    // factor > 1 zooms in, < 1 zooms out. If your hands feel reversed,
    // change "/ factor" to "* factor".
    zoomBy(factor: number) {
      if (!isFinite(factor) || factor <= 0) return;
      distTarget = clamp(distTarget / factor, CONFIG.minDistance, CONFIG.maxDistance);
    },
    dispose() {
      disposed = true;
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
      ro?.disconnect();
      disposables.forEach((d) => {
        try {
          d.dispose();
        } catch {
          /* already disposed */
        }
      });
      try {
        composer?.dispose?.();
        bloomPass?.dispose?.();
      } catch {
        /* ignore */
      }
      renderer.dispose();
      renderer.forceContextLoss();
      if (container.contains(renderer.domElement)) container.removeChild(renderer.domElement);
    },
  };
}