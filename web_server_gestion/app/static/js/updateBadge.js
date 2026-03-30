$(document).ready(function() {
    function updateAlertBadge() {
        $.ajax({
            url: '/api/alert_count',
            type: 'GET',
            dataType: 'json',
            success: function(data) {
                var alertCount = data.alert_count;
                if (alertCount > 0) {
                    $('#alertBadge').text(alertCount).removeClass('d-none');
                } else {
                    $('#alertBadge').addClass('d-none');
                }
            },
            error: function(error) {
                console.log('Erreur lors de la récupération du nombre d\'alertes : ', error);
            }
        });
    }

    updateAlertBadge(); // Mettre à jour une première fois au chargement de la page
    setInterval(updateAlertBadge, 5000); // Mettre à jour toutes les 5 secondes (5000 ms)

});





