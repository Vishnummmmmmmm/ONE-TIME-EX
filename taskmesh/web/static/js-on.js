document.documentElement.classList.add("js");
// If the animation files never load, show everything anyway.
setTimeout(() => document.documentElement.classList.contains("ready") || document.documentElement.classList.remove("js"), 4000);
