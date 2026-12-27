variable "BASE_LAYOUT" {}
variable "SOURCE_SHA" {}
target "deps" {
  context = "."
  dockerfile = "deploy/Dockerfile.sync"
  target = "dependencies"
}
target "front" {
  context = "."
  dockerfile = "deploy/Dockerfile.front"
}
target "beta" {
  context = "."
  dockerfile = "deploy/beta/Dockerfile.optimized"
  contexts = { browser-runtime = BASE_LAYOUT, sync-deps = "target:deps", preview-front = "target:front" }
  args = { SOURCE_SHA = SOURCE_SHA }
  platforms = ["linux/amd64"]
  attest = ["type=provenance,disabled=true"]
}
