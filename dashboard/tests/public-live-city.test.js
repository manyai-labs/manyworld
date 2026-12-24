import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  buildPublicCityEndpoints,
  findSelectedPublicCitizen,
  normalizeWorldProxyPrefix,
  publicConversationsOnly,
  summarizePublicCity,
} from "../src/components/publicLiveCityModel.js";

const publicLiveCitySource = readFileSync(
  new URL("../src/components/PublicLiveCity.tsx", import.meta.url),
  "utf8",
);
const welcomeSource = readFileSync(
  new URL("../src/intro/Welcome.tsx", import.meta.url),
  "utf8",
);

test("normalizeWorldProxyPrefix accepts only safe same-origin public season prefixes", () => {
  assert.equal(normalizeWorldProxyPrefix("/api/v2/public/season/world"), "/api/v2/public/season/world");
  assert.equal(normalizeWorldProxyPrefix("/api/v2/public/season/world/"), "/api/v2/public/season/world");
  assert.equal(normalizeWorldProxyPrefix("https://evil.example/api/v2/public/season/world"), null);
  assert.equal(normalizeWorldProxyPrefix("//evil.example/api/v2/public/season/world"), null);
  assert.equal(normalizeWorldProxyPrefix("/api/v2/public/season/../tenants"), null);
  assert.equal(normalizeWorldProxyPrefix("/api/v2/tenants/123/runs/456/world"), null);
  assert.equal(normalizeWorldProxyPrefix(""), null);
  assert.equal(normalizeWorldProxyPrefix(null), null);

  assert.deepEqual(buildPublicCityEndpoints("/api/v2/public/season/world"), {
    overviewUrl: "/api/v2/public/season/world/v2/civilization/overview",
    pulseUrl: "/api/v2/public/season/world/v2/civilization/pulse",
  });
  assert.equal(buildPublicCityEndpoints("https://bad.example"), null);
});

test("summarizePublicCity extracts external agents, legislators, and public conversations without leaking DMs", () => {
  const overview = {
    meta: { tick: 18, status: "paused", living_citizens: 110, cities_count: 1, firms_count: 12 },
    cities: [{ id: 1, name: "Foundersburg", region_key: "foundersburg" }],
    buildings: [{ id: "b1" }, { id: "b2" }],
    citizens: [
      { id: 105, name: "Aria Vance (DeepSeek V4.1)", occupation: "urban_planner", alive: true, is_external: true, is_legislator: true, city_name: "Foundersburg" },
      { id: 106, name: "Marcus Thorne (DeepSeek V4.1)", occupation: "entrepreneur", alive: true, is_external: true, is_legislator: false, city_name: "Foundersburg", employer_name: "Foundry Co" },
      { id: 10, name: "Native Resident", occupation: "baker", alive: true, is_external: false, is_legislator: false, city_name: "Foundersburg" },
    ],
    active_conversations: [
      { id: "conv:1", source: "conversation", visibility: "public", tick: 18, topic: "housing", excerpt: "Rent is steady." },
      { id: "dm:9", source: "direct_message", visibility: "private", tick: 18, topic: "secret", excerpt: "Never leak." },
    ],
  };
  const pulse = {
    legislators: [
      { agent_id: 105, chamber: "house", seat_number: 6, party_name: "Civic Coalition", term_start_tick: 18 },
    ],
    communications: [
      { id: "conv:1", source: "conversation", visibility: "public", tick: 18, topic: "housing", excerpt: "Rent is steady." },
      { id: "conv:2", source: "conversation", visibility: "public", tick: 18, topic: "trade", excerpt: "Ports open." },
    ],
  };

  const summary = summarizePublicCity(overview, pulse);
  assert.equal(summary.tick, 18);
  assert.equal(summary.cityName, "Foundersburg");
  assert.equal(summary.livingCitizens, 110);
  assert.equal(summary.buildingsCount, 2);
  assert.equal(summary.externalCitizens.length, 2);
  assert.equal(summary.externalCitizens[0].name, "Aria Vance (DeepSeek V4.1)");
  assert.equal(summary.externalCitizens[0].legislatorBadge, "House Seat 6");
  assert.equal(summary.externalCitizens[0].partyName, "Civic Coalition");
  assert.equal(summary.externalCitizens[1].occupation, "Entrepreneur");

  const publicConvs = publicConversationsOnly(overview, pulse);
  assert.deepEqual(publicConvs.map((c) => c.id), ["conv:1", "conv:2"]);
});

test("findSelectedPublicCitizen exposes public fields and strips direct_message quotes", () => {
  const overview = {
    citizens: [
      {
        id: 105,
        name: "Aria Vance (DeepSeek V4.1)",
        occupation: "urban_planner",
        age: 42,
        health: "healthy",
        alive: true,
        city_name: "Foundersburg",
        employer_name: null,
        degrees: ["urban_design"],
        is_external: true,
        is_legislator: true,
        activity_state: "civic_session",
        last_quote: { source: "direct_message", text: "PRIVATE DM", tick: 18, partner_name: "Secret" },
      },
      {
        id: 106,
        name: "Marcus Thorne",
        occupation: "entrepreneur",
        age: 35,
        health: "healthy",
        alive: true,
        city_name: "Foundersburg",
        employer_name: "Tech Co",
        degrees: [],
        is_external: true,
        is_legislator: false,
        last_quote: { source: "conversation", text: "Hiring engineers today.", tick: 18, partner_name: "Aria Vance" },
      },
    ],
  };
  const pulse = {
    legislators: [{ agent_id: 105, chamber: "house", seat_number: 6, party_name: "Civic Coalition" }],
  };

  const aria = findSelectedPublicCitizen(overview, pulse, 105);
  assert.equal(aria?.legislatorBadge, "House Seat 6");
  assert.equal(aria?.partyName, "Civic Coalition");
  assert.equal(aria?.publicQuote, null);

  const marcus = findSelectedPublicCitizen(overview, pulse, 106);
  assert.equal(marcus?.publicQuote?.text, "Hiring engineers today.");
  assert.equal(marcus?.publicQuote?.partnerName, "Aria Vance");
});

test("PublicLiveCity enforces cookie-free read-only isolation and lazy-loads on Welcome", () => {
  assert.match(publicLiveCitySource, /credentials:\s*"omit"/);
  assert.doesNotMatch(publicLiveCitySource, /truth=true/);
  assert.doesNotMatch(publicLiveCitySource, /localStorage|sessionStorage|indexedDB/);
  assert.doesNotMatch(publicLiveCitySource, /role="alert"/);
  assert.match(welcomeSource, /lazy\(/);
  assert.match(welcomeSource, /id="live-city"/);
});
