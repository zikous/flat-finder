import { mount } from "svelte";
import "@fontsource-variable/inter";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";
import App from "./App.svelte";

mount(App, { target: document.getElementById("app")! });
