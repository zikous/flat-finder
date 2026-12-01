import { mount } from "svelte";
import "@fontsource/dm-sans/400.css";
import "@fontsource/dm-sans/500.css";
import "@fontsource/dm-sans/700.css";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";
import App from "./App.svelte";

mount(App, { target: document.getElementById("app")! });
