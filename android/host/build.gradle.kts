plugins {
    kotlin("jvm") version "2.1.21"
    alias(libs.plugins.serialization)
}
kotlin.sourceSets.main { kotlin.srcDir("../app/src/main/java/io/monori/app/core") }
kotlin.sourceSets.test { kotlin.srcDir("../app/src/test/java") }
dependencies {
    implementation(libs.json)
    implementation(libs.http)
    implementation(libs.coroutines)
    testImplementation(libs.junit)
    testImplementation(libs.mock)
}
val native by tasks.registering(Exec::class) {
    workingDir("../native")
    commandLine("cargo", "build", "--locked")
}
tasks.test {
    dependsOn(native)
    systemProperty("java.library.path", file("../native/target/debug").absolutePath)
}
