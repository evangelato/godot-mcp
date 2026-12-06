extends CharacterBody2D
## Drifts right at a constant 60 px/s so tests can tell whether game time is
## passing; holding ui_right adds speed so tests can see recorded input.

func _physics_process(delta: float) -> void:
	position.x += 60.0 * delta
	if Input.is_action_pressed("ui_right"):
		position.x += 120.0 * delta
