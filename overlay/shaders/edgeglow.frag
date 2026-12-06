// The edge glow: a soft band along all four edges, its colour blended around the perimeter by an
// angle that drifts with `time`, its width breathing with `level`.
#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;
    float level;
    float intensity;
    float thickness;
    vec2 resolution;
    vec4 c0;
    vec4 c1;
    vec4 c2;
    vec4 c3;
};

void main()
{
    vec2 p = qt_TexCoord0 * resolution;
    float edge = min(min(p.x, resolution.x - p.x), min(p.y, resolution.y - p.y));
    float band = max(thickness * (0.6 + 0.4 * level), 1.0);
    float alpha = 1.0 - smoothstep(0.0, band, edge);

    vec2 centred = qt_TexCoord0 - 0.5;
    float turn = fract(atan(centred.y, centred.x) / 6.2831853 + 0.5 + time * (20.0 / 360.0)) * 4.0;
    vec4 colour;
    if (turn < 1.0) {
        colour = mix(c0, c1, turn);
    } else if (turn < 2.0) {
        colour = mix(c1, c2, turn - 1.0);
    } else if (turn < 3.0) {
        colour = mix(c2, c3, turn - 2.0);
    } else {
        colour = mix(c3, c0, turn - 3.0);
    }
    float a = alpha * mix(0.6, 1.0, intensity) * qt_Opacity;
    fragColor = vec4(colour.rgb * a, a); // premultiplied
}
