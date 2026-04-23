require("dotenv").config();
const express = require("express");
const path = require("path");

const app = express();
const PORT = Number(process.env.PORT) || 5500;

const firebaseConfig = {
  apiKey: process.env.FIREBASE_API_KEY || "",
  authDomain: process.env.FIREBASE_AUTH_DOMAIN || "",
  projectId: process.env.FIREBASE_PROJECT_ID || "",
  storageBucket: process.env.FIREBASE_STORAGE_BUCKET || "",
  messagingSenderId: process.env.FIREBASE_MESSAGING_SENDER_ID || "",
  appId: process.env.FIREBASE_APP_ID || ""
};

app.get("/api/health", (_req, res) => {
  res.json({ ok: true, service: "skillsphere-web", time: new Date().toISOString() });
});

app.get("/config.js", (_req, res) => {
  res.type("application/javascript");
  res.send(
    `window.__SKILLSPHERE_FIREBASE_CONFIG__ = ${JSON.stringify(firebaseConfig)};`
  );
});

app.use(express.static(__dirname));

app.get("*", (_req, res) => {
  res.sendFile(path.join(__dirname, "index.html"));
});

app.listen(PORT, () => {
  console.log(`SkillSphere server running at http://localhost:${PORT}`);
});
